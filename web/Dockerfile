FROM nginx:1.27-alpine
RUN apk add --no-cache openssl
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY locations.conf /etc/nginx/centralita-locations.conf
COPY --chmod=755 selfsigned-cert.sh /docker-entrypoint.d/05-selfsigned-cert.sh
COPY public/ /usr/share/nginx/html/
