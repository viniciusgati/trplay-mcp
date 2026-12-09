# -*- coding: utf-8 -*-
"""Gera um .trplay sintetico para os testes (sem dados reais)."""
import gzip
import os
import zipfile

TEXT = "\r\n".join([
    "<10:00:00:000>-TESTE.PRW-20-01/01/2026 10:00:00",
    "<Push>MINHAFUNC",
    '<V>CPEDIDO (C) (4) = "PED123"',
    "<10:00:00:001>-TESTE.PRW-21-01/01/2026 10:00:00",
    "<V>NTOTAL (N) (4) = 10",
    "<Push>(CB){|| LOK := OUTRA() }",
    "<Push>OUTRA",
    "<10:00:00:001>-OUTRA.PRW-5-01/01/2026 10:00:00",
    "<V>X (L) (4) = .T.",
    "<RETURN> .T.",
    "<Pop>OUTRA",
    "<OutScope>X (L) (4)",
    "<V>LOK (L) (2) = .T.",
    "<Pop>(CB){|| LOK := OUTRA() }",
    "<10:00:00:002>-TESTE.PRW-22-01/01/2026 10:00:00",
    '<V>CPEDIDO (C) (4) = "PED123"',
    "<10:00:00:003>-TESTE.PRW-23-01/01/2026 10:00:00",
    '<RETURN> "PED123"',
    "<Pop>MINHAFUNC",
    "<OutScope>CPEDIDO (C) (4)",
    "<OutScope>NTOTAL (N) (4)",
    "<OutScope>LOK (L) (2)",
]) + "\r\n"


def write_trplay(path, text=TEXT, chunks=3):
    raw = text.encode("latin-1")
    step = max(1, len(raw) // chunks)
    with open(path, "wb") as fh:
        for i in range(0, len(raw), step):
            blob = gzip.compress(raw[i:i + step], mtime=0)
            if len(blob) > 0xFFFF:
                raise ValueError("bloco grande demais")
            fh.write(("%04X" % len(blob)).encode("ascii"))
            fh.write(blob)
    return path


def write_zip(path, trplay_path):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.write(trplay_path, os.path.basename(trplay_path))
    return path

if __name__ == "__main__":
    print(write_trplay("sample.trplay"))
