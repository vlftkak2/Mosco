FROM nginx:stable-alpine
# NGINX_CONF: default.conf(HTTP) 또는 https.conf(운영 HTTPS, docker-compose.https.yml 이 지정)
ARG NGINX_CONF=default.conf
COPY mosco_app.inc /etc/nginx/mosco_app.inc
COPY ${NGINX_CONF} /etc/nginx/conf.d/default.conf
EXPOSE 80 443
