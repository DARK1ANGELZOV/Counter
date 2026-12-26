# gSASRec-style: causal transformer, many negatives, calibrated BCE (Petrov & Macdonald, RecSys'23); last-item query
import sys

import torch
import torch.nn as nn
import torch.nn.functional as F
from models import D, Stats, evaluate, np, recent, time

torch.backends.mha.set_fastpath_enabled(False)
torch.set_num_threads(6)
torch.manual_seed(0)
S = Stats(D["T2"])
te = D["te"]
keep = S.top[:15000]
ix = {i: n + 1 for n, i in enumerate(keep)}
L = 20
d = 96
M = len(keep) + 1
seq = [[ix[i] for i in l if i in ix][-L - 1 :] for l in S.users]
seq = [s for s in seq if len(s) > 1]
A = torch.zeros(len(seq), L + 1, dtype=torch.long)
for n, s in enumerate(seq):
    A[n, -len(s) :] = torch.tensor(s)
print("sequences", len(seq))


class M_(nn.Module):
    def __init__(s):
        super().__init__()
        s.e = nn.Embedding(M, d, padding_idx=0)
        s.p = nn.Embedding(L, d)
        nn.init.normal_(s.e.weight, 0, 0.05)
        s.t = nn.TransformerEncoder(
            nn.TransformerEncoderLayer(d, 2, d * 2, 0.3, batch_first=True, norm_first=True, activation="gelu"),
            2,
            enable_nested_tensor=False,
        )
        s.n = nn.LayerNorm(d)
        s.dr = nn.Dropout(0.3)
        s.register_buffer("mask", torch.triu(torch.full((L, L), float("-inf")), 1))

    def forward(s, x):
        h = s.dr(s.e(x) * d**0.5 + s.p.weight)
        pad = torch.zeros(x.shape).masked_fill(x == 0, -1e4)
        return s.n(s.t(h, mask=s.mask, src_key_padding_mask=pad))


m = M_()
o = torch.optim.AdamW(m.parameters(), 1e-3, weight_decay=1e-3)
t0 = time.time()
K = 256


def rank_all():
    m.eval()
    with torch.no_grad():
        q = torch.zeros(len(te), L, dtype=torch.long)
        for n, x in enumerate(te):
            s = [ix[i] for i in reversed(recent(x)) if i in ix][-L:]
            if s:
                q[n, -len(s) :] = torch.tensor(s)
        top = torch.cat([(m(b)[:, -1] @ m.e.weight.T).topk(40).indices for b in q.split(512)]).tolist()
    m.train()
    R = {id(x): [keep[j - 1] for j in r if j] for x, r in zip(te, top, strict=False)}
    return lambda x: recent(x) + R[id(x)]


ep = 0
while time.time() - t0 < float(sys.argv[1]):
    for b in torch.randperm(len(A)).split(256):
        x, y = A[b][:, :-1], A[b][:, 1:]
        h = m(x)
        k = (y > 0) & (x > 0)
        h = h[k]
        y = y[k]
        neg = torch.randint(1, M, (K,))
        lp = (h * m.e(y)).sum(-1)
        ln = h @ m.e(neg).T
        loss = F.cross_entropy(
            torch.cat([lp[:, None], ln + np.log((M - 1) / K)], 1), torch.zeros(len(y), dtype=torch.long)
        )
        o.zero_grad()
        loss.backward()
        o.step()
    ep += 1
    if ep % 5 == 0:
        print(ep, round(time.time() - t0), round(loss.item(), 3), flush=True)
evaluate("SASRec final", rank_all(), te)
