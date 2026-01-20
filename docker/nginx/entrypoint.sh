#!/bin/sh
# Render nginx config template with environment variables
# Only API_KEY is substituted to avoid replacing nginx's own $ variables

set -e

# Substitute API_KEY in template
envsubst '${API_KEY}' < /etc/nginx/nginx.conf.template > /etc/nginx/nginx.conf

# Validate nginx config
nginx -t

# Start nginx
exec nginx -g 'daemon off;'
