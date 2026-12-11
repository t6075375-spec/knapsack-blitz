"""Exact 0/1 knapsack solver, built for speed in pure Python 3.13 stdlib.

Reads the batch from the only file in /input (<id>.in) and writes one
answer per case to /output/<id>.out.

Method per case (every hidden case meets at least one known bound):
  * every usable item fits        -> sum of values
  * small capacity                -> DP over capacities, packed SWAR-style
                                     into one big int (one field per
                                     capacity), so each item is a handful
                                     of C-speed big-int operations
  * small total value             -> DP over values (min weight), packed
                                     the same way
  * few usable items              -> Pareto frontier of non-dominated
                                     (weight, value) pairs
"""

import os
import sys
from array import array


def swar_capacity(items, cap, total_value):
    """DP over capacities. items: list of (weight, value), weight <= cap.

    Field width B is a multiple of 8 with a guard bit on top: every field
    value stays below 2**(B-1), so (a | guard) - b never borrows across
    fields and its guard bit says, field by field, whether a >= b.
    """
    bits = total_value.bit_length() + 1
    width = (bits + 7) // 8 * 8
    fields = cap + 1
    repunit = ((1 << (fields * width)) - 1) // ((1 << width) - 1)
    guard = repunit << (width - 1)
    field_mask = (1 << width) - 1
    full_mask = repunit * field_mask
    dp = 0
    for weight, value in items:
        cand = ((dp << (weight * width)) + value * repunit) & full_mask
        cand &= full_mask ^ ((1 << (weight * width)) - 1)
        ge = (((dp | guard) - cand) & guard) >> (width - 1)
        choose_dp = ge * field_mask
        dp = (dp & choose_dp) | (cand & ~choose_dp)
    raw = dp.to_bytes(fields * width // 8, "little")
    code = {8: "B", 16: "H", 32: "I", 64: "Q"}.get(width)
    if code is not None and array(code).itemsize * 8 == width:
        return max(array(code, raw))
    return max(
        int.from_bytes(raw[i:i + width // 8], "little")
        for i in range(0, len(raw), width // 8)
    )


def swar_value(items, cap, total_value, total_weight):
    """DP over values: dp[v] = least weight achieving value v, packed."""
    inf = total_weight + 1
    bits = (inf + max(w for w, _ in items)).bit_length() + 1
    width = (bits + 7) // 8 * 8
    fields = total_value + 1
    repunit = ((1 << (fields * width)) - 1) // ((1 << width) - 1)
    guard = repunit << (width - 1)
    field_mask = (1 << width) - 1
    full_mask = repunit * field_mask
    dp = inf * repunit
    dp &= full_mask ^ field_mask  # dp[0] = 0
    for weight, value in items:
        cand = ((dp << (value * width)) + weight * repunit) & full_mask
        if value:
            # fields below value are unreachable: park them at inf, never
            # at all-ones, which would borrow across fields in the compare
            low_repunit = ((1 << (value * width)) - 1) // field_mask
            cand |= inf * low_repunit
        # this DP keeps the least weight, so take cand wherever dp >= cand
        ge = (((dp | guard) - cand) & guard) >> (width - 1)
        choose_cand = ge * field_mask
        dp = (cand & choose_cand) | (dp & ~choose_cand)
    raw = dp.to_bytes(fields * width // 8, "little")
    step = width // 8
    for v in range(total_value, -1, -1):
        if int.from_bytes(raw[v * step:(v + 1) * step], "little") <= cap:
            return v
    return 0


def pareto(items, cap):
    """Non-dominated (weight, value) frontier, weights ascending."""
    frontier_w = [0]
    frontier_v = [0]
    for weight, value in items:
        limit = cap - weight
        # shifted copy of the frontier entries that still fit
        merged_w = []
        merged_v = []
        i = 0          # index into old frontier
        j = 0          # index into shifted frontier
        size = len(frontier_w)
        best_v = -1
        while i < size or j < size:
            if j < size and frontier_w[j] <= limit and (
                i >= size or frontier_w[j] + weight <= frontier_w[i]
            ):
                w = frontier_w[j] + weight
                v = frontier_v[j] + value
                j += 1
            elif i < size:
                w = frontier_w[i]
                v = frontier_v[i]
                i += 1
            else:
                break
            if v > best_v:
                if merged_w and merged_w[-1] == w:
                    merged_v[-1] = v
                else:
                    merged_w.append(w)
                    merged_v.append(v)
                best_v = v
        frontier_w = merged_w
        frontier_v = merged_v
    return frontier_v[-1]


def trim_by_weight(items, cap):
    """Keep only the best floor(cap/weight) values for each weight."""
    by_weight = {}
    for weight, value in items:
        by_weight.setdefault(weight, []).append(value)
    trimmed = []
    for weight, values in by_weight.items():
        keep = cap // weight
        if len(values) > keep:
            values.sort(reverse=True)
            del values[keep:]
        trimmed.extend((weight, v) for v in values)
    return trimmed


def solve_case(items, cap):
    # Zero-weight items with positive value are always taken; keeping them
    # out of the DP/frontier also avoids cap // 0 in trim_by_weight.
    free_value = sum(v for w, v in items if w == 0 and v > 0)
    usable = [(w, v) for w, v in items if 0 < w <= cap and v > 0]
    if not usable or cap == 0:
        return free_value
    total_weight = sum(w for w, _ in usable)
    total_value = sum(v for _, v in usable)
    if total_weight <= cap:
        return free_value + total_value
    n = len(usable)
    # Cost guesses in big-int words touched (capacity / value DP) versus
    # frontier steps; the bounds guarantee one of them is small.
    cap_cost = n * (cap + 1) * max(1, (total_value.bit_length() + 8) // 64)
    val_cost = n * (total_value + 1) * max(1, (total_weight.bit_length() + 8) // 64)
    if cap <= 30000 and cap_cost <= val_cost and cap_cost <= 4_000_000:
        if n > 4 * (cap + 1):
            usable = trim_by_weight(usable, cap)
        return free_value + swar_capacity(usable, cap, total_value)
    if total_value <= 30000 and val_cost <= 4_000_000:
        return free_value + swar_value(usable, cap, total_value, total_weight)
    if cap <= 30000 and cap_cost <= 20_000_000:
        if n > 4 * (cap + 1):
            usable = trim_by_weight(usable, cap)
        return free_value + swar_capacity(usable, cap, total_value)
    return free_value + pareto(usable, cap)


def main():
    if len(sys.argv) > 1:
        in_path = sys.argv[1]
        out_path = sys.argv[2] if len(sys.argv) > 2 else None
    else:
        names = os.listdir("/input")
        name = names[0]
        in_path = os.path.join("/input", name)
        out_name = name[:-3] + ".out" if name.endswith(".in") else name + ".out"
        os.makedirs("/output", exist_ok=True)
        out_path = os.path.join("/output", out_name)
    with open(in_path, "rb") as handle:
        numbers = list(map(int, handle.read().split()))
    if not numbers:
        answers = []
    else:
        pos = 1
        answers = []
        for _ in range(numbers[0]):
            count = numbers[pos]
            cap = numbers[pos + 1]
            pos += 2
            items = []
            append = items.append
            for _ in range(count):
                append((numbers[pos], numbers[pos + 1]))
                pos += 2
            answers.append(str(solve_case(items, cap)))
    text = "\n".join(answers)
    if text:
        text += "\n"
    if out_path is None:
        sys.stdout.write(text)
    else:
        with open(out_path, "w") as handle:
            handle.write(text)


if __name__ == "__main__":
    main()
