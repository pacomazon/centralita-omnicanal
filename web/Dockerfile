# Softphone: JsSIP empaquetado para el navegador en tiempo de construcción (versión fijada)
FROM node:22-alpine AS jssip
WORKDIR /b
RUN npm init -y >/dev/null \
 && npm install --no-audit --no-fund jssip@3.14.2 esbuild@0.24.2 \
 && echo 'window.JsSIP = require("jssip");' > entry.js \
 && npx esbuild entry.js --bundle --minify --format=iife --platform=browser --outfile=jssip.min.js \
 && cp node_modules/jssip/LICENSE.md JSSIP-LICENSE.md
# Tipografía corporativa (Poppins, SIL OFL 1.1), servida localmente
RUN npm install --no-audit --no-fund @fontsource/poppins@5.3.1 \
 && mkdir fonts && for w in 400 600 700 800; do cp node_modules/@fontsource/poppins/files/poppins-latin-$w-normal.woff2 fonts/; done \
 && cp node_modules/@fontsource/poppins/LICENSE fonts/POPPINS-LICENSE.txt
# Inter (SIL OFL 1.1), la letra de la interfaz de Servora
RUN npm install --no-audit --no-fund @fontsource-variable/inter@5.3.1 \
 && cp node_modules/@fontsource-variable/inter/files/inter-latin-wght-normal.woff2 fonts/ \
 && cp node_modules/@fontsource-variable/inter/LICENSE fonts/INTER-LICENSE.txt

FROM nginx:1.27-alpine
RUN apk add --no-cache openssl
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY locations.conf /etc/nginx/centralita-locations.conf
COPY selfsigned-cert.sh /docker-entrypoint.d/05-selfsigned-cert.sh
RUN chmod 755 /docker-entrypoint.d/05-selfsigned-cert.sh
COPY public/ /usr/share/nginx/html/
COPY --from=jssip /b/jssip.min.js /b/JSSIP-LICENSE.md /usr/share/nginx/html/vendor/
COPY --from=jssip /b/fonts/ /usr/share/nginx/html/fonts/
