import unittest

import torch

from spark_music.model import Config, MusicLM


class CacheTest(unittest.TestCase):
    def test_cached_steps_match_full_forward(self):
        torch.manual_seed(0)
        m = MusicLM(Config(vocab=50, ctx=64, d=64, layers=2, heads=4, dropout=0.0)).eval()
        ids = torch.randint(0, 50, (3, 20))
        with torch.no_grad():
            full = m(ids)
            cache = m.new_cache()
            outs = [m(ids[:, :12], cache, 0)]
            for t in range(12, 20):
                outs.append(m(ids[:, t:t + 1], cache, t))
        got = torch.cat(outs, dim=1)
        self.assertTrue(torch.allclose(full, got, atol=1e-4), (full - got).abs().max())


if __name__ == "__main__":
    unittest.main()
