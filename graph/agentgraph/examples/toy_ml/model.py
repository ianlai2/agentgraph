"""One-feature linear regression fitted by gradient descent (standard library only)."""


def predict(xs: list[float], w: float, b: float) -> list[float]:
    return [w * x + b for x in xs]


def mse(xs: list[float], ys: list[float], w: float, b: float) -> float:
    return sum((p - y) ** 2 for p, y in zip(predict(xs, w, b), ys, strict=True)) / len(ys)


def fit(xs: list[float], ys: list[float], lr: float = 0.05, epochs: int = 2000) -> tuple[float, float]:
    w = b = 0.0
    n = len(xs)
    for _ in range(epochs):
        errs = [p - y for p, y in zip(predict(xs, w, b), ys, strict=True)]
        w -= lr * 2 * sum(e * x for e, x in zip(errs, xs, strict=True)) / n
        b -= lr * 2 * sum(errs) / n
    return w, b
