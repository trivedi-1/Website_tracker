"""HTTP for websites added on the dashboard (Python 3 standard library only).

Their addresses are typed in by a user, so the server must not be usable to reach its own or its
network's internal services. The name is looked up and checked before
connecting, so nothing at all reaches a refused address, and the socket that was actually connected is
checked again before anything is sent. Redirects and changing DNS answers are covered by both.
Connections are made directly (no HTTP proxy), so the checked address is the website's own.

ALLOW_PRIVATE_SITES=true in .env also allows intranet websites. Link-local addresses (where cloud
servers publish their credentials) stay blocked either way.
"""
import http.client
import ipaddress
import os
import socket
import ssl
import urllib.error
import urllib.request

MESSAGE = "This address points to a private or internal network, which is not allowed"


class Blocked(OSError):
    pass


def private_allowed(env=None):
    value = (env or os.environ).get("ALLOW_PRIVATE_SITES", "")
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def address_ok(address, allow_private=False):
    ip = ipaddress.ip_address(address.split("%")[0])
    ip = getattr(ip, "ipv4_mapped", None) or ip
    if ip.is_link_local or ip.is_multicast or ip.is_unspecified:
        return False
    return allow_private or ip.is_global


def opener(allow_private=False):
    """A urllib opener that only speaks HTTP(S) to allowed addresses."""
    class Plain(http.client.HTTPConnection):
        def connect(self):
            for found in socket.getaddrinfo(self.host, self.port, proto=socket.IPPROTO_TCP):
                if not address_ok(found[4][0], allow_private):
                    raise Blocked(MESSAGE)
            super().connect()
            if not address_ok(self.sock.getpeername()[0], allow_private):
                self.close()
                raise Blocked(MESSAGE)

    class Secure(http.client.HTTPSConnection, Plain):   # TLS starts only after Plain.connect() has checked
        pass

    class HTTP(urllib.request.HTTPHandler):
        def http_open(self, req):
            return self.do_open(Plain, req)

    class HTTPS(urllib.request.HTTPSHandler):
        def https_open(self, req):
            return self.do_open(Secure, req, context=ssl.create_default_context())

    class Redirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            if not newurl.lower().startswith(("http://", "https://")):
                raise urllib.error.URLError("Redirect to a non-web address was refused")
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    return urllib.request.build_opener(urllib.request.ProxyHandler({}), HTTP, HTTPS, Redirect)
