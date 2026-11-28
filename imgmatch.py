"""Image matching's candidate search with numpy, every pair found in one pass.

A band index: image i's two hashes, each band flipped in up to `flips` bits,
looked up among every image's first hash (pigeonhole: two hashes within maxd
bits differ by at most maxd//4 bits in some band, so no close pair is missed).
Then the hash-distance test; the aspect-ratio test stays with the caller."""
import numpy as np

if not hasattr(np, "bitwise_count"):        # numpy < 2.0
    raise ImportError("numpy too old")


def close_pairs(hashes, cuts, probes, maxd):
    """(i, j, distance, mirrored) arrays for every candidate pair i != j whose
    hashes are within maxd bits in the better orientation."""
    n = len(hashes)
    h = np.array(hashes, dtype=np.uint64).reshape(n, 2)
    found = []
    for b in range(len(cuts) - 1):
        lo, width = np.uint64(cuts[b]), cuts[b + 1] - cuts[b]
        mask = np.uint64((1 << width) - 1)
        key = ((h[:, 0] >> lo) & mask).astype(np.int64)     # what is indexed
        order = np.argsort(key, kind="stable")
        # a band is at most 16 bits: a table of every value's run in `order`
        # finds them by lookup, where searchsorted took 2/3 of the time
        count = np.bincount(key, minlength=1 << width)
        first = np.cumsum(count) - count
        for side in (0, 1):                                  # both of i's hashes
            q = ((h[:, side] >> lo) & mask).astype(np.int64)
            for m in probes[b]:
                want = q ^ m
                s, ln = first[want], count[want]
                if not ln.any():
                    continue
                i = np.repeat(np.arange(n), ln)
                j = order[np.arange(ln.sum()) - np.repeat(np.cumsum(ln) - ln, ln)
                          + np.repeat(s, ln)]
                found.append(i * n + j)
    if not found:
        empty = np.zeros(0, np.int64)
        return empty, empty, empty, np.zeros(0, bool)
    # sort and drop repeats: np.unique's hash table is ~50x slower here
    pair = np.concatenate(found)
    pair.sort()
    pair = pair[np.concatenate(([True], pair[1:] != pair[:-1]))]
    i, j = pair // n, pair % n
    keep = i != j
    i, j = i[keep], j[keep]
    d0 = np.bitwise_count(h[i, 0] ^ h[j, 0])
    d1 = np.bitwise_count(h[i, 0] ^ h[j, 1])
    mirrored = d1 < d0                       # the loop keeps unmirrored on a tie
    d = np.where(mirrored, d1, d0)
    close = d <= maxd
    return i[close], j[close], d[close], mirrored[close]
