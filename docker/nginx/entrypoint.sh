#!/bin/sh

set -e

# cp, not envsubst: every `$` in the template is an nginx runtime variable and a bare
# envsubst would eat them. A future placeholder needs an allow-list (`envsubst '${NAME}'`)
# and an assertion first: an unset name renders blank and survives `nginx -t`.
cp /etc/nginx/nginx.conf.template /etc/nginx/nginx.conf

# A broken config fails here with the parse error, not as a restart loop.
nginx -t

exec nginx -g 'daemon off;'
