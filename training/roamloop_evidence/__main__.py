"""Local no-model study."""

import json
from statistics import mean
from .core import GROUPS, Episode, cases
from .policies import decision


def report():
    data = {}
    for split in GROUPS:
        data[split] = {}
        for name in ("always_stop", "always_clear", "routed_clear", "fixed", "routed", "adaptive"):
            games = []
            for case in cases(split):
                game = Episode(case.key)
                while not game.done:
                    game.step(decision(game.view(), name))
                games.append(game)
            data[split][name] = {
                "total": len(games),
                "passed": sum(g.reward > 0 for g in games),
                "reads": sum(g.reads for g in games),
                "mean_reward": round(mean(g.reward for g in games), 5),
            }
    return data


if __name__ == "__main__":
    print(json.dumps(report(), sort_keys=True, indent=2))
