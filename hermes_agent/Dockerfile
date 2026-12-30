# Official, versioned multi-architecture image.
FROM nousresearch/hermes-agent:1.1.2

USER root
COPY configure.py /usr/local/lib/ha-hermes/configure.py
COPY entrypoint.sh /usr/local/bin/ha-hermes-entrypoint
RUN chmod 0755 /usr/local/bin/ha-hermes-entrypoint

# The wrapper configures the instance before delegating to the upstream
# entrypoint as PID 1 (preserving s6, migrations and privilege drop).
ENTRYPOINT ["/usr/local/bin/ha-hermes-entrypoint"]
CMD ["gateway", "run"]
