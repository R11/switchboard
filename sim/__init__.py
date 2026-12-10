"""The #20 lockstep simulator: today's host model against the edge-decided model, in virtual time, on line traces
(synthetic now; lab mode's measured ones later). README.md says what is modelled and how."""

__version__ = "0.1"

LABEL_NOTE = ("Synthetic, not measured: every line profile, load time and press statistic is a plausible guess until "
              "lab mode's traces replace it. The numbers compare the two models under identical conditions; they "
              "do not predict a real session.")
