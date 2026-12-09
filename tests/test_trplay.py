# -*- coding: utf-8 -*-
import os
import shutil
import sys
import tempfile
import unittest

AQUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(AQUI))

import server as srv  # noqa: E402
from sample import TEXT, write_trplay, write_zip  # noqa: E402


class TraceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(prefix="trplay-mcp-")
        cls.trplay = write_trplay(os.path.join(cls.dir, "sample.trplay"))
        cls.zip = write_zip(os.path.join(cls.dir, "sample.zip"), cls.trplay)
        cls.tr = srv.Trace(srv.decompress_trplay(cls.trplay).decode("latin-1"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, ignore_errors=True)

    def test_descompacta_multiplos_blocos(self):
        self.assertEqual(srv.decompress_trplay(self.trplay).decode("latin-1"), TEXT)

    def test_descompacta_zip(self):
        self.assertEqual(srv.decompress_trplay(self.zip).decode("latin-1"), TEXT)

    def test_indice(self):
        self.assertEqual(len(self.tr.frames), 3)
        self.assertIn(("TESTE.PRW", 21), self.tr.hits)
        self.assertIn(("TESTE.PRW", 22), self.tr.hits)

    def test_at_touched(self):
        out = srv.act_at(self.tr, {"file": "TESTE.PRW", "line": 22}, 0.0)
        self.assertIn("fn=MINHAFUNC", out)
        self.assertIn("CPEDIDO(C)=PED123", out)

    def test_at_state(self):
        out = srv.act_at(self.tr, {"file": "TESTE.PRW", "line": 22,
                                   "mode": "state"}, 0.0)
        self.assertIn("NTOTAL(N)=10", out)
        # private avaliada dentro do codeblock deve aparecer no frame chamador
        self.assertIn("LOK(L)=.T.", out)

    def test_stack(self):
        out = srv.act_stack(self.tr, {"file": "TESTE.PRW", "line": 22}, 0.0)
        self.assertIn("MINHAFUNC @ TESTE.PRW:20", out)

    def test_var(self):
        out = srv.act_var(self.tr, {"file": "TESTE.PRW", "line": 22,
                                    "name": "CPEDIDO"}, 0.0)
        self.assertIn("CPEDIDO(C)=PED123", out)

    def test_grep(self):
        out = srv.act_grep(self.tr, {"text": "PED123"}, 0.0)
        self.assertIn("CPEDIDO=PED123", out)

    def test_summary(self):
        out = srv.act_summary(self.tr, {}, 0.0)
        self.assertIn("events=", out)
        self.assertIn("sources=2", out)

    def test_arquivo_inexistente(self):
        with self.assertRaises(ValueError):
            srv.act_at(self.tr, {"file": "NAOEXISTE.PRW", "line": 1}, 0.0)


if __name__ == "__main__":
    unittest.main()
