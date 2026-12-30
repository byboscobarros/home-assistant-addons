FROM nousresearch/hermes-agent:v1.1.2

USER root

COPY configure.py /usr/local/lib/ha-hermes/configure.py
COPY entrypoint.sh /usr/local/bin/ha-hermes-entrypoint

RUN chmod 0755 /usr/local/bin/ha-hermes-entrypoint

ENTRYPOINT ["/usr/local/bin/ha-hermes-entrypoint"]

CMD ["gateway", "run"]