# atlas-postgres for deploy/oss: the official postgres:16 (Debian 13) plus the pgvector 0.8.7
# extension, with gosu replaced by the setpriv shim (why: ./Dockerfile, the same base).
#
# WHY NOT pgvector/pgvector AS THE BASE (2026-12-25). That image is postgres:16-trixie plus one
# compiled extension, but it is rebuilt only when pgvector releases, so it keeps the Debian
# packages of that day: by December 2026 its newest digest for this tag carried 20 fixable HIGHs
# (Kerberos, OpenSSL, zstd, glibc, zlib, passwd) that postgres:16-trixie had already fixed. The
# base is therefore the official image, and only the extension's own files come from pgvector's
# build. They are made for the same major and Debian release, and vector.so links nothing but libc.
#
# Debian 13 rather than the pgvector default (bookworm): on bookworm the image also carries
# Perl 5.36 with three fixable CRITICALs and 16 HIGHs (Trivy 0.75.0, 2026-10-25); trixie's
# Perl 5.40 has none. An install initialised on the earlier bookworm image moves glibc
# 2.36 -> 2.41 with this image: run tools/db_collation_check.sh after the upgrade (SECURITY.md).
#
# Both FROM lines are tag plus digest, followed by Dependabot (docker, directory
# /deploy/postgres). They must name the same Postgres major and the same Debian release. The
# extension is only CREATEd by the retrieval add-on; the base install does not use it.
FROM pgvector/pgvector:0.8.7-pg16-trixie@sha256:c28c0b700f3f1b5eec14082b31ad6e7c8a566d14386323609c615315e7c0ffc8 AS pgvector

FROM postgres:16-trixie@sha256:8c56a5f8982cf54400049fdfa1887ac6c3894f9a3c2e1c96646a69a7b9751084

# Delete first, in its own layer: a scanner (Trivy) reads each layer, and a file merely
# overwritten in a later layer still reports the Go binary of the earlier one; a deletion
# (whiteout) does not.
RUN rm /usr/local/bin/gosu
COPY gosu /usr/local/bin/gosu
RUN chmod 0755 /usr/local/bin/gosu \
 && gosu nobody true \
 && [ "$(gosu postgres id -un)" = postgres ]

# The extension: the library, its JIT bitcode, the control file and SQL scripts, the licence.
COPY --from=pgvector /usr/lib/postgresql/16/lib/vector.so /usr/lib/postgresql/16/lib/
COPY --from=pgvector /usr/lib/postgresql/16/lib/bitcode/vector.index.bc /usr/lib/postgresql/16/lib/bitcode/
COPY --from=pgvector /usr/lib/postgresql/16/lib/bitcode/vector /usr/lib/postgresql/16/lib/bitcode/vector
COPY --from=pgvector /usr/share/postgresql/16/extension/vector.control /usr/share/postgresql/16/extension/vector--*.sql /usr/share/postgresql/16/extension/
COPY --from=pgvector /usr/share/doc/pgvector /usr/share/doc/pgvector

# No package manager in the running image. Nothing in it uses apt at runtime: the entrypoint,
# pg_isready, the gosu shim and the vector extension don't. Purging it (dpkg, offline, so the same
# base digest still gives the same files) closes every later finding in apt. Neither package is
# Essential or Protected, and dpkg refuses if anything installed still depends on them.
RUN dpkg --purge apt libapt-pkg7.0 \
 && ! dpkg -s apt >/dev/null 2>&1 \
 && ! dpkg -s libapt-pkg7.0 >/dev/null 2>&1 \
 && pg_config --version | grep -q ' 16\.'

# The copied extension loads in this server: a throwaway cluster, one CREATE EXTENSION, one
# distance. A base of another major, or a library it cannot load, fails the build here.
RUN gosu postgres sh -euc ' \
      initdb -D /tmp/smoke -A trust >/dev/null; \
      printf "%s\n" "CREATE EXTENSION vector" "SELECT '"'"'[1,2]'"'"'::vector <-> '"'"'[1,3]'"'"'::vector AS distance" \
        | postgres --single -D /tmp/smoke -c exit_on_error=on postgres > /tmp/smoke.out; \
      grep -q "distance = \"1\"" /tmp/smoke.out; \
      rm -rf /tmp/smoke /tmp/smoke.out'
