from app import known_model as km


def test_no_data_gives_default_curve():
    m = km.fit([])
    assert 4500 < m.midpoint() < 5500
    assert m.p(500) > 0.9 and m.p(50000) < 0.1 and m.p(0) is None


def test_data_moves_midpoint():
    samples = [(r, 1) for r in range(100, 12000, 100)] + [(r, 0) for r in range(12000, 40000, 300)]
    assert 9000 < km.fit(samples).midpoint() < 15000


def test_monotone_and_one_surprise_moves_little():
    base = [(r, 1) for r in range(100, 8000, 100)] + [(r, 0) for r in range(8000, 30000, 300)]
    m1, m2 = km.fit(base), km.fit(base + [(20000, 1)])
    assert m1.p(1000) > m1.p(5000) > m1.p(20000)
    assert abs(m2.midpoint() - m1.midpoint()) < 0.1 * m1.midpoint()


def test_ignores_unranked_and_separable_data_stays_finite():
    m = km.fit([(1000, 1)] * 500 + [(2000, 0)] * 500 + [(0, 0)] * 100)
    assert 0 <= m.p(1500) <= 1
    assert 1000 <= m.midpoint() <= 2000
