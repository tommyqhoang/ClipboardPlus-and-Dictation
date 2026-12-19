"""Give each frozen macOS process a trust store before it opens HTTPS connections."""

import os

# The bundled Python's OpenSSL defaults point into the build machine's Python
# framework, which a standalone Mac app cannot assume exists. Keep custom trust
# settings intact, including a directory configured without a certificate file.
if "SSL_CERT_FILE" not in os.environ and "SSL_CERT_DIR" not in os.environ:
    if os.path.isfile("/etc/ssl/cert.pem"):
        os.environ["SSL_CERT_FILE"] = "/etc/ssl/cert.pem"
