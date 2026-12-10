"""Per-player delay: each seat's own delay d_i, solved from the pair round trips (min sum d, then max d)."""

import math

import numpy as np


def pair_needs(U, DN, I, T, theta):
    """Frames each pair and each seat's own loop needs; returns (P[i][j] for i < j, own[i], RTT[i][j] in s)."""
    N = len(U)
    Ib = [[0.0 if a == b else 0.5 * (I[a][b] + I[b][a]) for b in range(N)] for a in range(N)]
    rtt = [[U[a] + DN[a] if a == b else U[a] + Ib[a][b] + DN[b] + U[b] + Ib[b][a] + DN[a] for b in range(N)]
           for a in range(N)]
    P = {}
    for i in range(N):
        for j in range(i + 1, N):
            P[(i, j)] = int(math.ceil((rtt[i][j] + 2 * theta) / T - 1e-9))
    own = [int(math.ceil((U[i] + DN[i] + theta) / T - 1e-9)) for i in range(N)]
    return P, own, rtt, Ib


def solve_d(P, own, N, dmin=0):
    """Integer d minimising sum(d), then max(d), subject to d_i + d_j >= P[(i, j)] and d_i >= max(own_i, dmin)."""
    from scipy.optimize import Bounds, LinearConstraint, milp
    lo = np.array([max(own[i], dmin) for i in range(N)], dtype=float)
    if N == 1:
        return [int(lo[0])]
    A = np.zeros((len(P), N))
    b = np.zeros(len(P))
    for k, ((i, j), p) in enumerate(sorted(P.items())):
        A[k, i] = A[k, j] = 1.0
        b[k] = p
    hi = np.full(N, 10000.0)
    r1 = milp(np.ones(N), constraints=[LinearConstraint(A, b, np.inf)], integrality=np.ones(N),
              bounds=Bounds(lo, hi))
    if not r1.success:
        raise RuntimeError("per-player delay: stage 1 failed: %s" % r1.message)
    best = round(r1.fun)
    # stage 2: variables d_0..d_N-1, z; minimise z, with sum(d) <= best and d_i <= z
    A2 = np.zeros((len(P), N + 1))
    A2[:, :N] = A
    S = np.zeros((1, N + 1))
    S[0, :N] = 1.0
    Z = np.zeros((N, N + 1))
    for i in range(N):
        Z[i, i], Z[i, N] = 1.0, -1.0
    c = np.zeros(N + 1)
    c[N] = 1.0
    r2 = milp(c, constraints=[LinearConstraint(A2, b, np.inf), LinearConstraint(S, -np.inf, best + 0.5),
                              LinearConstraint(Z, -np.inf, 0.0)],
              integrality=np.ones(N + 1), bounds=Bounds(np.append(lo, 0.0), np.append(hi, 10000.0)))
    if not r2.success:
        raise RuntimeError("per-player delay: stage 2 failed: %s" % r2.message)
    return [int(round(x)) for x in r2.x[:N]]


def solve_offsets(d, U, DN, Ib, T, theta):
    """The smallest offsets o >= 0 meeting every pair's constraint (Bellman-Ford); raises on a positive cycle."""
    N = len(d)
    w = [[None if s == c else U[s] + Ib[s][c] + DN[c] + theta - d[s] * T for c in range(N)] for s in range(N)]
    o = [0.0] * N
    for it in range(N + 1):
        moved = False
        for s in range(N):
            for c in range(N):
                if s != c and o[s] + w[s][c] > o[c] + 1e-12:
                    o[c] = o[s] + w[s][c]
                    moved = True
        if not moved:
            break
    else:
        raise RuntimeError("per-player delay: no offsets satisfy the constraints (a positive cycle)")
    lo = min(o)
    return [x - lo for x in o]


def deadline_leads(o, DN, Ib):
    """h_s: seat s's helper decides frame f at S(f) - h_s, in time to reach every player console c by S(f) + o_c."""
    N = len(o)
    return [max((Ib[s][c] if s != c else 0.0) + DN[c] - o[c] for c in range(N)) for s in range(N)]


def solve(U, DN, I, T, theta, dmin=0):
    """Everything the model needs: d (frames), o (s), h (s), and the inputs, for the notes."""
    N = len(U)
    P, own, rtt, Ib = pair_needs(U, DN, I, T, theta)
    d = solve_d(P, own, N, dmin)
    o = solve_offsets(d, U, DN, Ib, T, theta)
    h = deadline_leads(o, DN, Ib)
    # the up leg: each seat's press reaches its helper by its deadline with theta to spare
    for s in range(N):
        assert d[s] * T - h[s] - o[s] - U[s] >= theta - 1e-9, (s, d, o, h)
    return {"d": d, "o": o, "h": h, "rtt": rtt, "pair_need": {"%d-%d" % k: v for k, v in sorted(P.items())},
            "own_need": own}
