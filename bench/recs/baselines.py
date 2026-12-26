"""Classic algorithms on the same test: popular, co-visitation, ItemKNN, EASE, iALS."""

from models import CAT, D, Stats, covis, evaluate, np, recent, time

S = Stats(D["T2"])
te = D["te"]
print(len(te), "queries; new:", sum(bool({i for i, g in q[2].items() if g == 3} - {e[1] for e in q[1]}) for q in te))
evaluate("popular", lambda q: S.top[:40], te)
evaluate("last viewed + popular", lambda q: recent(q) + S.top[:40], te)
evaluate("category popular", lambda q: recent(q) + [i for i in S.bycat[CAT[recent(q)[0]]][:40]], te)


def cv(q):
    c = covis(S, q)
    return recent(q) + [i for i, _ in sorted(c.items(), key=lambda x: -x[1])] + S.bycat[CAT[recent(q)[0]]][:20]


evaluate("co-visitation", cv, te)
import scipy.sparse as sp

keep = [i for i in S.top if len(S.bycat)][:7000]
ix = {i: n for n, i in enumerate(keep)}
rows = [(u, ix[i]) for u, l in enumerate(S.users) if len(l) > 1 for i in l if i in ix]
X = sp.csr_matrix((np.ones(len(rows), np.float32), tuple(np.array(rows).T)), shape=(len(S.users), len(keep)))
G = (X.T @ X).toarray().astype(np.float32)


def matrix_rank(B):
    def f(q):
        v = np.zeros(len(keep), np.float32)
        for n, i in enumerate(recent(q)[:20]):
            if i in ix:
                v += B[ix[i]] * 0.8**n
        return recent(q) + [keep[j] for j in np.argsort(-v)[:40] if v[j] > 0] + S.bycat[CAT[recent(q)[0]]][:20]

    return f


n = np.sqrt(np.diag(G)) + 1e-6
C = G / np.outer(n, n) * (G / (G + 5))
np.fill_diagonal(C, 0)
evaluate("ItemKNN (cosine)", matrix_rank(C), te)
t = time.time()
for lam in (20, 100):
    P = np.linalg.inv(G + lam * np.eye(len(keep), dtype=np.float32))
    B = -P / np.diag(P)
    np.fill_diagonal(B, 0)
    evaluate(f"EASE λ={lam}", matrix_rank(B), te)
print("ease s", time.time() - t)
# iALS
k = 64
rng = np.random.default_rng(0)
X = X[np.asarray(X.sum(1)).ravel() > 1]
X.sort_indices()
V = rng.normal(0, 0.1, (X.shape[1], k)).astype(np.float32)
a, reg = 20.0, 20.0


def half(X, V):
    A0 = V.T @ V + reg * np.eye(k)
    U = np.zeros((X.shape[0], k), np.float32)
    for u in range(X.shape[0]):
        Vu = V[X.indices[X.indptr[u] : X.indptr[u + 1]]]
        U[u] = np.linalg.solve(A0 + a * Vu.T @ Vu, (1 + a) * Vu.sum(0)) if len(Vu) else 0
    return U


Xt = X.T.tocsr()
for _ in range(5):
    U = half(X, V)
    V = half(Xt, U)


def als(q):
    idx = [ix[i] for i in recent(q)[:20] if i in ix]
    if not idx:
        return recent(q) + S.bycat[CAT[recent(q)[0]]][:20]
    Vu = V[idx]
    s = V @ np.linalg.solve(V.T @ V + reg * np.eye(k) + a * Vu.T @ Vu, (1 + a) * Vu.sum(0))
    return recent(q) + [keep[j] for j in np.argsort(-s)[:60]]


evaluate("iALS k=64", als, te)
