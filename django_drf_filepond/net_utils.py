# Utility functions for network-related operations.
# This utils module is currently focused on supporting
# the FETCH view and carrying out processes to verify
# the correctness / validity of addresses.
import ipaddress
import logging
import socket
from urllib.parse import urlsplit

from django.core.exceptions import ValidationError
from django.core.validators import URLValidator

from rest_framework.exceptions import ParseError

LOG = logging.getLogger(__name__)


BLOCKED_IP_RANGES = [
    # private address ranges - IPv4 (as defined in RFC1918)
    ipaddress.ip_network('10.0.0.0/8'),
    ipaddress.ip_network('192.168.0.0/16'),
    ipaddress.ip_network('172.16.0.0/12'),
    # CGNAT shared space
    ipaddress.ip_network('100.64.0.0/10'),
    # Documentation address blocks (TEST-NET) (RFC5737)
    ipaddress.ip_network('192.0.2.0/24'),
    ipaddress.ip_network('198.51.100.0/24'),
    ipaddress.ip_network('203.0.113.0/24'),
    # Benchmarking Methodology (RFC2544) addresses
    ipaddress.ip_network('198.18.0.0/15'),
    # 6to4 anycast relay
    ipaddress.ip_network('192.88.99.0/24'),
    # Link-local / loopback / this host addresses (v4/v6)
    ipaddress.ip_network('127.0.0.0/8'), # v4 loopback
    ipaddress.ip_network('0.0.0.0/8'), # v4 this host
    ipaddress.ip_network('::1/128'), # Loopback
    ipaddress.ip_network('::/128'), # Unspecified address
    ipaddress.ip_network('fe80::/10'), # v6 link-local
    ipaddress.ip_network('fc00::/7'), # v6 RFC1918 link-local equivalent
    ipaddress.ip_network('fd00::/8'), # v6 RFC1918 link-local equivalent
    ipaddress.ip_network('ff02::/16'), # v6 multicast link-local
    # Also block v4-mapped v6 addresses and similar 6to4/NAT64 or Teredo v6
    ipaddress.ip_network('::ffff:0:0/96'),
    ipaddress.ip_network('64:ff9b::/96'),
    ipaddress.ip_network('64:ff9b:1::/48'),
    ipaddress.ip_network('2001::/32'),
    ipaddress.ip_network('2002::/16'),
    # cloud metadata services
    ipaddress.ip_network('169.254.0.0/16')
]

# Validate a provided URL to ensure that it represents a public
# address and is not pointing to one of a number of blocked networks
# that may be used for SSRF.
def _validate_url(url):
    # Begin by using Django's URL validator to see we've been given
    # a correctly structured URL.
    validator = URLValidator(message=('An invalid URL <%s> has been '
                                        'provided' % (url)))
    try:
        validator(url)
    except ValidationError as e:
        raise ParseError(str(e))
    
    # Now check URL isn't targeting an IP in any any of the blocked ranges
    # or trying to do anything else suspicious.
    split_url = urlsplit(url)
    scheme = split_url.scheme
    hostname = split_url.hostname
    port = split_url.port or 0
    if (scheme not in ['http', 'https']) or (port not in [0, 443, 80]):
        raise ValidationError(
            'Invalid URL specified, request must be HTTP or HTTPS '
            'using port 80 or 443')

    addr_info = socket.getaddrinfo(hostname, port)
    # addr_info may return multiple addresses so need to check all
    # of them.
    for ip_info in addr_info:
        addr = ip_info[4][0]
        try:
            resolved_ip = ipaddress.ip_address(addr)
        except socket.gaierror as e:
            LOG.debug('Error looking up requested IP: %s' % (e))
            raise ValidationError(
                'Request to invalid network address not permitted.')
        
        # Is this an IPv4-mapped v6 address? If so check the v4 address
        if (isinstance(resolved_ip, ipaddress.IPv6Address) and
                hasattr(resolved_ip, 'ipv4_mapped') and
                resolved_ip.ipv4_mapped):
            resolved_ip = resolved_ip.ipv4_mapped

        # Do standard checks based on the ipaddress library
        # to see if we should block this address
        if ((not resolved_ip.is_global)
                or resolved_ip.is_private
                or resolved_ip.is_link_local
                or resolved_ip.is_loopback
                or resolved_ip.is_multicast
                or resolved_ip.is_reserved
                or (isinstance(resolved_ip, ipaddress.IPv6Address) 
                    and resolved_ip.is_site_local)
                or resolved_ip.is_unspecified):
            raise ValidationError(
                'Request to invalid network address not permitted.')
        
        # Now check against our custom validation list of blocked addresses
        if any(resolved_ip in nw for nw in BLOCKED_IP_RANGES):
            raise ValidationError(
                'Request to invalid network address not permitted.')