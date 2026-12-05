"""Per-player delay (#20, R11 at 19:03Z): each seat i gets its own delay d_i, solved, not assumed.

Seat i's press at its run n plays at frame n + d_i on every console. Console c plays frame f at S(f) + o_c, where S
is the schedule every helper shares and o_c is that console's own wall-clock offset. Seat s's press, sent at
S(n) + o_s, has to reach console c (up s's modem, helper s to helper c, down c's modem: the one-way loop L_sc) by the
time c plays it, S(n) + d_s T + o_c, with a margin theta:

    d_s T + o_c - o_s >= L_sc + theta        for every player pair s != c
    d_s T            >= U_s + DN_s + theta   (its own press back on its own console)

Adding the two directions of a pair removes the offsets: (d_i + d_j) T >= RTT_ij + 2 theta, RTT the full loop
(modem + internet + modem, both ways). Only round trips are measurable (the agreed clock rule): the internet leg is
taken as half the pair's round trip each way, and each modem leg as its own up and down budgets. With that split,
every cycle's constraint is implied by its pairs', so the offsets always exist once d meets the pair constraints.

The objective: minimise the sum of d_i (the average delay a player feels), then, among those, the largest d_i.
Minimising the largest alone is degenerate: the farthest pair fixes it and leaves every other seat's d free, so it
does nothing for the near players. The sum puts the cost on the seats whose paths are long, which is the aim; the
second stage only splits it evenly where the sum does not care (two seats, or all pairs alike). d is in whole
frames, so an odd pair need can leave one seat (the solver's pick) a frame below the rest."""

import math

import numpy as np


def pair_needs(U, DN, I, T, theta):
    """Frames each pair and each seat's own loop needs. U[s], DN[s]: seat s's modem up and down budgets (s);
    I[a][b]: the internet budget from helper a to helper b (s). Returns (P[i][j] for i < j, own[i], RTT[i][j] in s)."""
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
    """The smallest offsets o >= 0 with o_c - o_s >= L_sc + theta - d_s T for every pair (longest paths,
    Bellman-Ford); L_sc = U_s + Ib[s][c] + DN_c. Raises if the system has no solution (a positive cycle)."""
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
