"""Two-way sync between the local clipboard history and a Clipboard+ account.

Pure logic over a `Store` and a cloud client, so it runs (and is tested) without a
network. One round: apply a pending "clear everywhere", send new text and links, pull
what the account has (adding, linking and applying changes and deletions), tell the
account about local deletions, then mirror changed favorites and labels. Every step is safe to
repeat, so an interrupted round is simply run again.

Deleting works both ways. A deletion or clear here is sent to the account (and so shows
on the web). A deletion on the web reaches this device through the pull's `deletedItems`,
and, for anything that window misses (a web "clear all", a long-offline device), through
`_reconcile`, which compares this history with the account's complete listing.
Retention (`Store.prune`) is the one local-only removal: it never touches the account,
and the pruned copies are not added back.
"""

from __future__ import annotations

import random
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

import clipboardplus as cp
import clipstore

INTERVAL_SECONDS = 60.0  # Between rounds while everything is fine.
OVERLAP_SECONDS = 120.0  # A pull starts this long before the last success.
BACKOFF_START_SECONDS = 30.0
BACKOFF_MAX_SECONDS = 600.0
MAX_PUSH_BATCHES = 10  # Per round: up to 1000 items, then the next round continues.
CURSOR = clipstore.META_CURSOR
CLEAR_PENDING = clipstore.META_CLEAR
CLEARED = clipstore.META_CLEARED
PRUNED = clipstore.META_PRUNED

# Reconciliation with the account's complete listing (see `Engine._reconcile`).
RECONCILE_INTERVAL_SECONDS = 30 * 60.0  # At most this often, unless asked (Sync now).
RECONCILE_MIN_AGE_SECONDS = 10 * 60.0  # Items confirmed more recently are never removed.
RECONCILE_BULK_MIN = 20  # Removing more than this many, and over half of the synced items,
RECONCILE_BULK_SHARE = 0.5  # is a "bulk" removal (a web clear-all): a full pull must agree.


class CloudClient(Protocol):
    def pull(self, since: float | None) -> cp.Pull: ...
    def push(self, items: list[clipstore.Item]) -> None: ...
    def toggle_favorite(self, cloud_id: str) -> bool | None: ...
    def set_label(self, cloud_id: str, label: str) -> None: ...
    def delete(self, cloud_id: str) -> None: ...
    def clear(self, *, favorites: bool) -> None: ...
    def list_ids(self) -> cp.Listing: ...


@dataclass
class Report:
    pushed: int = 0
    pulled: int = 0
    deleted: int = 0
    removed: int = 0  # Items removed here because the account no longer has them.
    errors: list[str] = field(default_factory=list)


def request_clear(store: clipstore.Store, *, favorites: bool) -> None:
    """Ask for the account's history to be cleared too (done on the next round)."""
    store.meta_set(CLEAR_PENDING, "all" if favorites else "keep")


def request_reconcile(store: clipstore.Store) -> None:
    """Ask the next round to compare this history with the account's full listing."""
    store.meta_set(clipstore.META_RECONCILE_NOW, "1")


def _stamp(key: str) -> str:
    """`type|time|` of a sync key: enough to find an item the server rewrote."""
    return "|".join(key.split("|", 2)[:2]) + "|"


class Engine:
    def __init__(
        self,
        store: clipstore.Store,
        cloud: CloudClient,
        clock: Callable[[], float] = time.time,
        jitter: Callable[[], float] = random.random,
    ) -> None:
        self._store = store
        self._cloud = cloud
        self._clock = clock
        self._jitter = jitter
        self._failures = 0
        self._delay: float | None = None
        self._cleared = 0.0  # Account items copied before this were cleared here.
        # idle (not run yet), ok, offline, error, or auth (the key was refused).
        self.state = "idle"

    def retry_delay(self) -> float | None:
        """Seconds to wait before trying again after a failure; None when healthy."""
        return self._delay

    def run_once(self) -> Report:
        report = Report()
        self._newest_pulled: float | None = None
        if self.state == "auth":
            return report  # Stopped until the user reconnects (a new engine).
        started = self._clock()
        try:
            self._round(report)
        except cp.AuthError:
            self.state = "auth"
            report.errors.append("Clipboard+ no longer accepts this key.")
            return report
        except (cp.SyncError, sqlite3.Error) as exc:
            self._failures += 1
            base = min(BACKOFF_MAX_SECONDS, BACKOFF_START_SECONDS * 2 ** (self._failures - 1))
            self._delay = base * (0.8 + 0.4 * self._jitter())
            offline = isinstance(exc, cp.SyncError) and exc.status is None
            self.state = "offline" if offline else "error"
            report.errors.append(str(exc))
            return report
        self._failures, self._delay, self.state = 0, None, "ok"
        self._advance_cursor(started)
        return report

    def _advance_cursor(self, started: float) -> None:
        """Move the pull cursor using the server's clock where possible.

        The server filters `since` by its own clock, so a cursor from this computer's
        clock skips items for good once the clock runs more than OVERLAP_SECONDS fast.
        The newest server `updatedAt` seen is a safe cursor (deletions are fetched
        with the same `since`). With nothing new pulled the cursor stays put; only the
        very first round falls back to the local clock, as before."""
        newest = self._newest_pulled
        previous = self._store.meta_get(CURSOR)
        try:
            current = float(previous) if previous else None
        except ValueError:
            current = None
        if newest is not None:
            moved = newest if current is None else max(current, newest)
        elif current is None:
            moved = started
        else:
            return
        self._store.meta_set(CURSOR, repr(moved))

    # -- one round ---------------------------------------------------------
    def _round(self, report: Report) -> None:
        self._clear()
        self._push(report)
        pulled = self._pull(report)
        self._deletions(report, pulled)
        self._reconcile(report)
        self._favorites()
        self._labels()

    def _clear(self) -> None:
        mode = self._store.meta_get(CLEAR_PENDING)
        if not mode:
            return
        self._cloud.clear(favorites=mode == "all")
        # Copies made here while the clear was on its way may have been uploaded and then
        # cleared with the rest; they are still in this history, so send them again.
        cleared = self._cleared_at()
        if cleared:
            self._store.relink_since(cleared)
        # The account is now empty of everything deleted here, so those deletions
        # need not be sent one by one.
        self._store.drop_tombstones()
        self._store.meta_set(CLEAR_PENDING, "")

    def _cleared_at(self) -> float:
        try:
            return float(self._store.meta_get(CLEARED) or 0.0)
        except ValueError:
            return 0.0

    def _push(self, report: Report) -> None:
        for _ in range(MAX_PUSH_BATCHES):
            batch = self._store.dirty(cp.BATCH)
            sendable = []
            for item in batch:
                if len(item.text.encode("utf-8")) > cp.MAX_BYTES:
                    self._store.set_skip(item.id)
                else:
                    sendable.append(item)
            for item in self._send(sendable):
                self._store.mark_pushed(
                    item.id,
                    cp.sync_key(item.kind, cp.created_ms(item.created_at), item.text),
                    # An upload can switch a favorite on but never off.
                    cloud_favorite=item.cloud_favorite or item.favorite,
                    updated_at=item.updated_at,
                    cloud_label=item.label if item.favorite else "",
                    now=self._clock(),
                )
                report.pushed += 1
            if len(batch) < cp.BATCH:
                return

    def _send(self, items: list[clipstore.Item]) -> list[clipstore.Item]:
        """The items the account accepted. Refused ones are skipped for good."""
        if not items:
            return []
        try:
            self._cloud.push(items)
        except cp.SyncError as exc:
            if exc.status not in (400, 413):
                raise
            if len(items) == 1:
                self._store.set_skip(items[0].id)
                return []
            # One bad item refuses the whole batch: find it by sending them singly.
            return [accepted for item in items for accepted in self._send([item])]
        return items

    def _pull(self, report: Report) -> cp.Pull:
        cursor = self._store.meta_get(CURSOR)
        try:
            since = float(cursor) - OVERLAP_SECONDS if cursor else None
        except ValueError:
            since = None  # A damaged cursor means a full pull, not a sync loop that never recovers.
        pulled = self._cloud.pull(since)
        self._newest_pulled = max((item.updated_at for item in pulled.items), default=None)
        self._cleared = self._cleared_at()
        try:
            pruned = float(self._store.meta_get(PRUNED) or 0.0)
        except ValueError:
            pruned = 0.0
        # Items the user deleted here but the account has not heard about yet must
        # not come back.
        doomed = self._store.tombstones()
        ids = {t.cloud_id for t in doomed if t.cloud_id}
        stamps = {_stamp(t.cloud_key) for t in doomed if t.cloud_key}
        for cloud_item in sorted(pulled.items, key=lambda i: i.created_ms):
            key = cp.sync_key(cloud_item.kind, cloud_item.created_ms, cloud_item.text)
            if cloud_item.id in ids or _stamp(key) in stamps:
                continue
            if self._merge(cloud_item, key, pruned):
                report.pulled += 1
        for removed in pulled.deleted:
            gone = self._store.find_by_key(
                cp.sync_key(removed.kind, removed.created_ms, removed.prefix)
            ) or self._store.find_by_key_prefix(cp.sync_key(removed.kind, removed.created_ms, ""))
            if gone is not None:
                self._store.delete_local(gone.id)
                report.deleted += 1
        return pulled

    def _merge(self, cloud_item: cp.CloudItem, key: str, pruned: float = 0.0) -> bool:
        """Fold one account item into the history. True when it was added."""
        local = self._store.find_by_cloud_id(cloud_item.id)
        if local is None:
            local = self._store.find_by_key(key) or self._store.find_by_key_prefix(_stamp(key))
            if local is None:
                # The same copy saved by another client has a different time; on this
                # device identical content is one item, whatever the time apart.
                local = self._store.find_text(cloud_item.text)
            if local is not None and local.cloud_id not in ("", cloud_item.id):
                return False  # The account holds this content twice; one is enough here.
        if local is None:
            if cloud_item.created_ms / 1000 <= self._cleared:
                return False  # Cleared here: an older copy must not come back.
            if not cloud_item.favorite and cloud_item.created_ms / 1000 <= pruned:
                return False  # Retention removed it here on purpose: not a new item.
            return self._store.add_cloud(cloud_item, key, now=self._clock()) is not None

        pending = local.favorite != local.cloud_favorite or local.label != local.cloud_label
        if not local.cloud_key:
            # Never sent: the account already has it, so there is nothing to send.
            self._store.mark_pushed(
                local.id,
                key,
                cloud_favorite=cloud_item.favorite,
                updated_at=local.updated_at,
                cloud_label=cloud_item.label,
                now=self._clock(),
            )
        if local.cloud_id != cloud_item.id:
            # The account's copy may carry another time or text than this device's
            # (an upload refused as a duplicate, a rewritten link): its key is the
            # one a later deletion will name.
            self._store.link(local.id, cloud_item.id, cloud_item.favorite, key, now=self._clock())
        elif local.cloud_favorite != cloud_item.favorite:
            self._store.link(local.id, cloud_item.id, cloud_item.favorite, now=self._clock())
        # A pending local change wins only when it is the newer one.
        keep_local = pending and local.updated_at >= cloud_item.updated_at
        if not keep_local and (
            local.favorite != cloud_item.favorite or local.label != cloud_item.label
        ):
            self._store.apply_cloud(
                local.id,
                favorite=cloud_item.favorite,
                label=cloud_item.label,
                updated_at=cloud_item.updated_at,
            )
        return False

    def _deletions(self, report: Report, pulled: cp.Pull) -> None:
        unresolved: list[clipstore.Tombstone] = []
        for tombstone in self._store.tombstones():
            cloud_id = tombstone.cloud_id or self._resolve(tombstone, pulled)
            if cloud_id:
                self._cloud.delete(cloud_id)  # 404 counts as done.
                self._store.clear_tombstone(tombstone)
                report.deleted += 1
            else:
                unresolved.append(tombstone)
        if not unresolved:
            return
        # Sent but never linked (the account's copy is older than the pull window):
        # look at everything once. Whatever is still not found is not there.
        everything = self._cloud.pull(None)
        for tombstone in unresolved:
            cloud_id = self._resolve(tombstone, everything)
            if cloud_id:
                self._cloud.delete(cloud_id)
                report.deleted += 1
            self._store.clear_tombstone(tombstone)

    @staticmethod
    def _resolve(tombstone: clipstore.Tombstone, pulled: cp.Pull) -> str:
        wanted = _stamp(tombstone.cloud_key) if tombstone.cloud_key else ""
        for cloud_item in pulled.items:
            key = cp.sync_key(cloud_item.kind, cloud_item.created_ms, cloud_item.text)
            if key == tombstone.cloud_key or (wanted and _stamp(key) == wanted):
                return cloud_item.id
        return ""

    def _reconcile(self, report: Report) -> None:
        """Remove what was deleted on the web from this history.

        The pull only reports deletions made inside its window, so this compares the
        history with the account's complete listing. It runs at most every 30 minutes,
        or on the next round after `request_reconcile` (Sync now), and only ever removes
        items under ALL of these rules:

        1. The listing must be complete: every page read without error, every row a valid
           id, and an explicit "no more pages" at the end, within the item cap. A failed,
           partial, capped or malformed listing removes nothing.
        2. An item qualifies only when it has an account id, is text or a link, has no
           unsent change (upload, favorite or label), was confirmed by the account at
           least 10 minutes ago, and has no deletion waiting to be sent.
        3. Its id must be absent from the listing.
        4. A second complete listing, taken at once, must agree: paging can skip an item
           when the account changes mid-read. Only items absent from both are removed.
        5. A bulk removal (more than 20 items and over half of the synced items here,
           which includes a web "clear all" and an empty account) also needs a full pull
           (`pull(None)`, another route) to hold none of those ids.
        Anything that fails a rule is left alone until the next attempt.
        Removed items leave no tombstone: the account is not told, it already knows.
        """
        now = self._clock()
        forced = self._store.meta_get(clipstore.META_RECONCILE_NOW) == "1"
        try:
            last = float(self._store.meta_get(clipstore.META_RECONCILED) or 0.0)
        except ValueError:
            last = 0.0
        if not forced and 0 < last <= now < last + RECONCILE_INTERVAL_SECONDS:
            return
        self._reconcile_now(report, now)  # Offline raises: tried again next round.
        self._store.meta_set(clipstore.META_RECONCILED, repr(now))
        self._store.meta_set(clipstore.META_RECONCILE_NOW, "")

    def _reconcile_now(self, report: Report, now: float) -> None:
        candidates = self._store.reconcile_candidates(now - RECONCILE_MIN_AGE_SECONDS)
        if not candidates:
            return
        gone = self._absent(candidates)
        if not gone:
            return
        again = self._absent([item for item in candidates if item.id in gone])
        if again is None:
            return
        doomed = [item for item in candidates if item.id in gone and item.id in again]
        total = self._store.synced_count()
        if len(doomed) > RECONCILE_BULK_MIN and len(doomed) > RECONCILE_BULK_SHARE * total:
            present = {i.id.lower() for i in self._cloud.pull(None).items}
            doomed = [item for item in doomed if item.cloud_id.lower() not in present]
        for item in doomed:
            self._store.delete_local(item.id)
            report.removed += 1

    def _absent(self, candidates: list[clipstore.Item]) -> set[int] | None:
        """Ids of `candidates` missing from a complete listing; None when it is not usable."""
        try:
            listing = self._cloud.list_ids()
        except cp.SyncError as exc:
            if exc.status is None:
                raise  # Offline: the round fails and backs off as usual.
            return None  # This route failed: leave everything as it is.
        if not listing.complete:
            return None
        held = {identifier.lower() for identifier in listing.ids}
        return {item.id for item in candidates if item.cloud_id.lower() not in held}

    def _favorites(self) -> None:
        for item in self._store.pending_favorites():
            state = self._cloud.toggle_favorite(item.cloud_id)
            # None: the account no longer has it; a later pull removes it here.
            self._store.link(item.id, item.cloud_id, item.favorite if state is None else state)
            self._store.mark_label(item.id, "")  # A toggle drops the account's label.

    def _labels(self) -> None:
        for item in self._store.pending_labels():
            self._cloud.set_label(item.cloud_id, item.label)
            self._store.mark_label(item.id, item.label)
