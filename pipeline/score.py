"""Quality score from 0 to 100 (PLAN.md section 4, step 7). Weights are in config/rules.yaml."""


def _clamp(x: float) -> float:
    return min(max(x, 0.0), 1.0)


def score(candidate, rules: dict) -> int:
    vk, cfg = rules["vk"], rules["score"]
    weights = cfg["weights"]
    # The gentlest climb with the official gain scores nothing for steepness.
    floor = vk["official_gain_m"] / (vk["max_length_km"] * 1000)
    gradient = candidate.gain_m / candidate.length_m
    parts = {
        "steepness": (gradient - floor) / (cfg["full_gradient"] - floor),
        "marked_trail": candidate.marked_share,
        "difficulty_tags": candidate.graded_share,
        "access": 1 - candidate.access_m / (vk["max_access_km"] * 1000),
    }
    total = sum(weights[name] * _clamp(value) for name, value in parts.items())
    if round(candidate.gain_m) < vk["official_gain_m"]:
        total -= cfg["under_official_gain_penalty"]
    return int(max(total, 0.0) + 0.5)
