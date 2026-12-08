# Bundled TradingView Time-Bar Client

This directory redistributes the Linux/amd64 executable of the owner's private
`moosavimaleki/trading-view-client` project at the owner's request. Private source,
HAR captures, cookies and credentials are not included. A binary is not a means
of keeping its implementation secret: it can be inspected or reverse engineered.

`manifest.json` pins the source commit, source-tree digest, Go version, dependency
version, compressed SHA-256 and executable SHA-256. The executable is gzip
compressed with a zero timestamp (about 2.7 MB). Python verifies its checksum and
atomically extracts it to `$XDG_CACHE_HOME/tradingviewdata` (default `~/.cache`).
The cached executable is also checked before every use.

GitHub Actions needs neither Go, Git credentials nor access to the private repo.
The binary is built with CGO disabled and targets the existing Linux/amd64 runner.
Other platforms fail explicitly instead of silently installing another client.

Only time bars use this executable. Range capture, separate phantom capture,
range indices, source-quality checks and merge policy remain on the existing
Python websocket path. Time resolutions map to `1`, `60`, `1D`, etc.

Requests use `-output json -once`. The original stdout is recorded as
`client_stdout` in the immutable raw archive **before Python parsing**, including
on timeout or a nonzero exit. This is client NDJSON, not original websocket wire
traffic. Exactly one complete history for the requested market/resolution is
required. All received history bars, including the latest bar, are archived;
the existing downstream collector still removes the latest bar before merging.
Unix seconds are converted directly to UTC; the host timezone is irrelevant.

The default is guest access. `TV_AUTH_TOKEN` can be inherited from the environment
but is not embedded in the binary, passed on the command line or recorded in raw.
The old username/password environment variables are not used by this client.
`TV_TIME_TIMEOUT_SEC` controls the startup deadline (default 45, range 1..300).
Subprocess collection has an additional five-second outer timeout.

## Verify

```bash
python scripts/verify_trading_view_client.py
```

This checks, extracts and executes the binary's help command without network access.

## Rebuild

Use the private canonical checkout at the pinned commit, with a clean worktree:

```bash
go test ./...
CGO_ENABLED=0 GOOS=linux GOARCH=amd64 go build -trimpath -buildvcs=false \
  -ldflags="-s -w -buildid=" -o /tmp/tvfeed ./cmd/tvfeed
```

Recompress deterministically with gzip `mtime=0`, update both SHA-256 values,
binary size, source commit/tree digest and toolchain version in `manifest.json`,
and re-run the adapter tests. Review the build for credentials before publication.
Never copy HAR captures or private source into this repository.

The upstream private project is not assigned a new source license here.
Dependency and toolchain notices are in `LICENSE-coder-websocket.txt`,
`LICENSE-Go.txt` and `NOTICE-Go-Debian.txt` (the complete notices supplied by
the Go toolchain package).
