"""What a 16550 at one UART divisor reads from 8N1 bytes sent at another: a modem whose DTE rate the call locked,
fed by a Saturn whose UART is at the wrong divisor. Half-bit resolution; a framing error is still delivered."""


def rate_change(data, tx_div, rx_div, lead=60):
    """lead: idle half-bit units before the first start bit, which sets where the receiver samples."""
    bits = [1] * lead
    for b in data:
        for v in [0] + [(b >> i) & 1 for i in range(8)] + [1]:
            bits += [v] * (2 * tx_div)
    bits += [1] * (40 * rx_div)
    out, i, step = [], 1, 2 * rx_div
    while i < len(bits):
        if bits[i - 1] == 1 and bits[i] == 0:
            mid = i + step // 2
            if mid + 9 * step >= len(bits):
                break
            out.append(sum(bits[mid + (k + 1) * step] << k for k in range(8)))
            i = mid + 9 * step
        else:
            i += 1
    return bytes(out)
