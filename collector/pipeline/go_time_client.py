"""Time-bar adapter for the pinned, prebuilt trading-view-client executable."""
from __future__ import annotations

import gzip
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import subprocess
import tempfile

import pandas as pd

ARTIFACT_ROOT = Path(__file__).resolve().parents[2] / 'vendor' / 'trading-view-client'


def binary_path():
    if platform.system() != 'Linux' or platform.machine().lower() not in ('x86_64', 'amd64'):
        raise RuntimeError('The bundled trading-view-client requires Linux/amd64')
    manifest = json.loads((ARTIFACT_ROOT / 'manifest.json').read_text(encoding='utf-8'))
    cache = Path(os.getenv('XDG_CACHE_HOME') or Path.home() / '.cache') / 'tradingviewdata'
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / ('tvfeed-' + manifest['binary_sha256'])
    if target.is_file() and not target.is_symlink():
        with target.open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() == manifest['binary_sha256']:
                target.chmod(0o700)
                return target
    payload = (ARTIFACT_ROOT / manifest['archive']).read_bytes()
    if hashlib.sha256(payload).hexdigest() != manifest['archive_sha256']:
        raise RuntimeError('trading-view-client compressed artifact checksum mismatch')
    binary = gzip.decompress(payload)
    if len(binary) != manifest['binary_bytes'] or hashlib.sha256(binary).hexdigest() != manifest['binary_sha256']:
        raise RuntimeError('trading-view-client executable checksum mismatch')
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=cache, prefix='tvfeed-', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(binary)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.chmod(0o700)
        os.replace(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return target


class GoTimeClient:
    def __init__(self):
        self.timeout = int(os.getenv('TV_TIME_TIMEOUT_SEC', '45'))
        if not 1 <= self.timeout <= 300:
            raise ValueError('TV_TIME_TIMEOUT_SEC must be between 1 and 300')

    def get_hist(self, *, symbol, exchange, interval, n_bars, raw_request=None):
        if int(n_bars) <= 0 or str(interval).upper().endswith('R'):
            raise ValueError('GoTimeClient requires a positive bar count and a time resolution')
        market = f'{exchange}:{symbol}'
        command = [str(binary_path()), '-symbol', market, '-resolution', str(interval),
                   '-bars', str(int(n_bars)), '-output', 'json', '-once',
                   '-startup-timeout', f'{self.timeout}s']
        try:
            completed = subprocess.run(command, capture_output=True, timeout=self.timeout + 5, check=False)
        except subprocess.TimeoutExpired as exc:
            self._preserve(raw_request, exc.stdout or b'')
            raise RuntimeError('trading-view-client timed out before completing the time-bar request') from exc
        self._preserve(raw_request, completed.stdout)
        if completed.returncode:
            # Do not echo arbitrary subprocess output, which could contain private feed metadata.
            raise RuntimeError(f'trading-view-client time request failed (exit {completed.returncode})')
        history = []
        try:
            for line in completed.stdout.splitlines():
                event = json.loads(line)
                if not isinstance(event, dict):
                    raise ValueError('Invalid event')
                if event.get('type') == 'history':
                    if event.get('symbol') != market or event.get('resolution') != str(interval):
                        raise ValueError('Wrong history symbol or resolution')
                    if not isinstance(event.get('candles'), list):
                        raise ValueError('Invalid history candles')
                    history.append(event['candles'])
            if len(history) != 1 or not history[0]:
                raise ValueError('Expected exactly one completed nonempty history')
            rows = []
            for candle in history[0]:
                if not isinstance(candle, dict):
                    raise ValueError('Invalid candle')
                if candle.get('forming'):
                    raise ValueError('Unexpected projection in regular history')
                row = [candle[k] for k in ('time', 'open', 'high', 'low', 'close')]
                row.append(candle.get('volume') if candle.get('volume') is not None else 0.)
                if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in row):
                    raise ValueError('Invalid numeric candle')
                if row[2] < max(row[1], row[3], row[4]) or row[3] > min(row[1], row[2], row[4]):
                    raise ValueError('Invalid OHLC ordering')
                rows.append(row)
            frame = pd.DataFrame(rows, columns=['time', 'open', 'high', 'low', 'close', 'volume'], dtype='float64')
            if not frame.time.is_monotonic_increasing or not frame.time.is_unique:
                raise ValueError('Time history contains unordered or duplicate buckets')
            frame.index = pd.DatetimeIndex(pd.to_datetime(frame.pop('time'), unit='s', utc=True), name='datetime')
            return frame
        except (ValueError, KeyError, TypeError, OverflowError) as exc:
            raise RuntimeError('Invalid or incomplete time history from trading-view-client') from exc

    @staticmethod
    def _preserve(raw_request, payload):
        if raw_request is not None:
            # This is the client's original NDJSON, not a websocket wire frame.
            raw_request.archive.record(raw_request.fields, 'client_stdout', payload)
