#!/bin/sh
# Install the nginx config, prove it parses, then hand the process to nginx.

set -e

# A plain copy, not envsubst: the template carries no ${...} placeholder - every
# `$` in it is one of nginx's own runtime variables ($host, $remote_addr,
# $proxy_add_x_forwarded_for), and a bare `envsubst` would eat all of them.
#
# If a placeholder is ever added, render it with an explicit allow-list
# (`envsubst '${SERVER_NAME}' < ...`) and assert the name first
# (`: "${SERVER_NAME:?must be set}"`): envsubst expands an unset name to an empty
# string, and a blank directive is the failure mode that survives `nginx -t`.
cp /etc/nginx/nginx.conf.template /etc/nginx/nginx.conf

# Fail here, with the parse error in the container log, rather than letting a
# broken config surface as a restart loop.
nginx -t

exec nginx -g 'daemon off;'
