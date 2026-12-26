import math

def straight_line(xi, yi, ti, acc_len):
    """Calculate coordinates of a Straight Line."""
    xj = xi + math.sin(ti) * acc_len
    yj = yi + math.cos(ti) * acc_len
    tj = ti
    return xj, yj, tj

def arc_line(xi, yi, ti, acc_len, alin_rs):
    """Calculate coordinates of an Arc Line."""
    xri = 0
    yri = alin_rs * -1

    trj = acc_len / alin_rs
    xs = 0
    ys = 0
    ts = math.pi / 2

    xe = math.sin(trj) * alin_rs + xri
    ye = math.cos(trj) * alin_rs + yri
    te = ts + trj

    if math.atan2(xe, ye) >= 0:
        tse = math.atan2(xe, ye)
    else:
        tse = math.atan2(xe, ye) + 2 * math.pi

    tdel = ti - ts
    tro = tse + tdel
    lse = math.sqrt((xe - xs) ** 2 + (ye - ys) ** 2)
    xe = xs + math.sin(tro) * lse
    ye = ys + math.cos(tro) * lse

    xdel = xi - xs
    ydel = yi - ys

    xe = xe + xdel
    ye = ye + ydel
    te = te + tdel

    xj = xe
    yj = ye
    tj = te

    return xj, yj, tj

def clothoid_xc(length, asqu):
    """Calculate Clothoid Xc."""
    iter_count = 10
    xc = 0
    for i in range(iter_count):
        xc += ((-1) ** i / math.factorial(2 * i)) * \
              ((length ** (4 * i + 1)) / (4 * i + 1)) * \
              (1 / (4 ** i * asqu ** (2 * i)))
    return xc

def clothoid_yc(length, asqu):
    """Calculate Clothoid Yc."""
    iter_count = 10
    yc = 0
    for i in range(iter_count):
        yc += ((-1) ** i / math.factorial(2 * i + 1)) * \
              ((length ** (4 * i + 3)) / (4 * i + 3)) * \
              (1 / (2 ** (2 * i + 1) * asqu ** (2 * i + 1)))
    return yc

def clothoid_line(xi, yi, ti, acc_len, alin_rs, alin_re, alin_len):
    """Calculate coordinates of a Clothoid Line."""
    if alin_rs == 0:
        factor = True
        rs = 0
        re = alin_re * -1
    elif alin_re == 0:
        factor = False
        rs = 0
        re = alin_rs * -1
    elif abs(alin_rs) > abs(alin_re):
        factor = True
        rs = alin_rs * -1
        re = alin_re * -1
    else:
        factor = False
        rs = alin_re * -1
        re = alin_rs * -1

    if rs == 0:
        ls = 0
    else:
        ls = (alin_len * re) / (rs - re)

    loe = alin_len + ls
    asqu = loe * re

    if factor:
        le = acc_len + ls
    else:
        le = loe - acc_len

    if factor:
        xo = clothoid_xc(ls, asqu)
        yo = clothoid_yc(ls, asqu)
        sin_t = math.sin(ls ** 2 / (2 * asqu))
        cos_t = math.cos(ls ** 2 / (2 * asqu))
        
        angle = math.atan2(cos_t, sin_t)
        to = angle if angle >= 0 else angle + 2 * math.pi
        
        xom = xo
        yom = yo
        tom = to
    else:
        xo = clothoid_xc(loe, asqu)
        yo = clothoid_yc(loe, asqu)
        sin_t = math.sin(loe ** 2 / (2 * asqu))
        cos_t = math.cos(loe ** 2 / (2 * asqu))
        
        angle = math.atan2(cos_t, sin_t)
        to = angle if angle >= 0 else angle + 2 * math.pi
        
        xom = xo * -1
        yom = yo
        tom = math.pi - to

    xdel = xi - xom
    ydel = yi - yom
    tdel = ti - tom

    xe = clothoid_xc(le, asqu)
    ye = clothoid_yc(le, asqu)
    sin_t = math.sin(le ** 2 / (2 * asqu))
    cos_t = math.cos(le ** 2 / (2 * asqu))
    
    angle = math.atan2(cos_t, sin_t)
    te = angle if angle >= 0 else angle + 2 * math.pi

    if factor:
        xem = xe
        yem = ye
        tem = te
    else:
        xem = xe * -1
        yem = ye
        tem = math.pi - te

    xot = xom + xdel
    yot = yom + ydel

    xt = xem + xdel
    yt = yem + ydel

    xot_t = xt - xot
    yot_t = yt - yot
    
    angle = math.atan2(xot_t, yot_t)
    tot_t = angle if angle >= 0 else angle + 2 * math.pi

    tot_t_del = tdel + tot_t
    lot = math.sqrt(xot_t ** 2 + yot_t ** 2)

    xj = xot + math.sin(tot_t_del) * lot
    yj = yot + math.cos(tot_t_del) * lot

    if tem + tdel > math.pi * 2:
        tj = tem + tdel - math.pi * 2
    elif tem + tdel < 0:
        tj = tem + tdel + math.pi * 2
    else:
        tj = tem + tdel

    return xj, yj, tj

def newton_raphson(ri, li, xlen):
    xi = li
    while True:
        fx = xi + (xi ** 5) / (40 * (ri ** 2) * (xlen ** 2)) - li
        fxd = 1 + (xi ** 4) / (10 * (ri ** 2) * (xlen ** 2))
        xj = xi - fx / fxd
        if xi == xj:                              # juga di panjang nol, ujung lurus parabolanya
            break
        elif 0.9999999 < abs(xi / xj) < 1.0000001:
            break
        else:
            xi = xj
    return xj

def newton_raphson_x(ri, li):
    xi = li
    while True:
        fx = xi + (xi ** 3) / (40 * (ri ** 2)) - li
        fxd = 1 + (3 * xi ** 2) / (40 * (ri ** 2))
        if fxd == 0: # prevent div by zero
            return xi
        xj = xi - fx / fxd
        if 0.9999999 < abs(xi / xj) < 1.0000001:
            break
        elif xi == xj:
            break
        else:
            xi = xj
    return xj

def cubic_parabola_line(xi, yi, ti, acc_len, alin_rs, alin_re, alin_len):
    """Calculate coordinates of a Cubic Parabola Line."""
    if alin_rs == 0:
        factor = True
    elif alin_re == 0:
        factor = False
    elif abs(alin_rs) > abs(alin_re):
        factor = True
    else:
        factor = False

    if alin_rs == 0:
        rx = alin_re * -1
    else:
        rx = alin_rs * -1

    if factor:
        length = acc_len
    else:
        length = alin_len - acc_len

    xlen = newton_raphson_x(rx, alin_len)

    if factor:
        xo = 0
        yo = 0
        to = math.pi / 2
    else:
        xo = newton_raphson(rx, alin_len, xlen)
        yo = (xo ** 3) / (6 * rx * xlen)
        sin_t = math.sin(math.atan((xo ** 2) / (2 * rx * xlen)))
        cos_t = math.cos(math.atan((xo ** 2) / (2 * rx * xlen)))
        
        angle = math.atan2(cos_t, sin_t)
        to = angle if angle >= 0 else angle + 2 * math.pi

    if factor:
        xom = xo
        yom = yo
        tom = to
    else:
        xom = xo * -1
        yom = yo
        tom = math.pi - to

    xe = newton_raphson(rx, length, xlen)
    ye = (xe ** 3) / (6 * rx * xlen)
    sin_t = math.sin((xe ** 2) / (2 * rx * xlen))
    cos_t = math.cos((xe ** 2) / (2 * rx * xlen))
    
    angle = math.atan2(cos_t, sin_t)
    te = angle if angle >= 0 else angle + 2 * math.pi

    if factor:
        xem = xe
        yem = ye
        tem = te
    else:
        xem = xe * -1
        yem = ye
        tem = math.pi - te

    xdel = xi - xom
    ydel = yi - yom
    tdel = ti - tom

    xot = xom + xdel
    yot = yom + ydel

    xt = xem + xdel
    yt = yem + ydel

    xot_t = xt - xot
    yot_t = yt - yot

    angle = math.atan2(xot_t, yot_t)
    tot_t = angle if angle >= 0 else angle + 2 * math.pi
    
    tot_t_del = tdel + tot_t
    lot = math.sqrt(xot_t ** 2 + yot_t ** 2)

    xj = xot + math.sin(tot_t_del) * lot
    yj = yot + math.cos(tot_t_del) * lot

    if tem + tdel > 2 * math.pi:
        tj = tem + tdel - 2 * math.pi
    elif tem + tdel < 0:
        tj = tem + tdel + 2 * math.pi
    else:
        tj = tem + tdel

    return xj, yj, tj

def process_alignment_data(align_data):
    nb_line = len(align_data)
    types = [""] * nb_line
    lens = [0.0] * nb_line
    rads = [0.0] * nb_line
    rade = [0.0] * nb_line

    for i in range(nb_line):
        temp_type = align_data[i].get("linetype", "")
        if temp_type == "Straight":
            types[i] = "ST"
            lens[i] = align_data[i]["linelength"]
            rads[i] = 0
            rade[i] = 0
        elif temp_type == "Arc":
            types[i] = "AR"
            lens[i] = align_data[i]["linelength"]
            rads[i] = align_data[i]["linerads"]
            rade[i] = 0
        elif temp_type == "Clothoid":
            types[i] = "CL"
            lens[i] = align_data[i]["linelength"]
            rads[i] = align_data[i]["linerads"]
            rade[i] = align_data[i]["linerade"]
        elif temp_type == "Cubic Parabola":
            types[i] = "CP"
            lens[i] = align_data[i]["linelength"]
            rads[i] = align_data[i]["linerads"]
            rade[i] = align_data[i]["linerade"]

    return types, lens, rads, rade

def generate_layout_from_stations(align_data, stations):
    """
    Main function to calculate coordinates of the alignment based on specific stations.
    stations: list of station numbers (floats) starting from 0.0.
    Returns list of dicts: [{"station": s, "x": x, "y": y, "angle": angle, "valid": True/False}]
    """
    if not stations: return []
    
    # Sort stations to ensure correct sequential calculation
    stations = sorted(stations)
    
    xi = [0.0]
    yi = [0.0]
    ti = [math.pi / 2]

    alin_types, alin_lens, alin_rads, alin_rade = process_alignment_data(align_data)
    
    alin_x_end = [0.0] * len(alin_types)
    alin_y_end = [0.0] * len(alin_types)
    alin_t_end = [0.0] * len(alin_types)
    alin_acc = []

    # Calculate end points of each global alignment block and accumulation length
    for i in range(len(alin_types)):
        c_xi = xi[0] if i == 0 else alin_x_end[i - 1]
        c_yi = yi[0] if i == 0 else alin_y_end[i - 1]
        c_ti = ti[0] if i == 0 else alin_t_end[i - 1]

        if alin_types[i] == "ST":
            temp_alin = straight_line(c_xi, c_yi, c_ti, alin_lens[i])
        elif alin_types[i] == "AR":
            temp_alin = arc_line(c_xi, c_yi, c_ti, alin_lens[i], alin_rads[i])
        elif alin_types[i] == "CL":
            temp_alin = clothoid_line(c_xi, c_yi, c_ti, alin_lens[i], alin_rads[i], alin_rade[i], alin_lens[i])
        elif alin_types[i] == "CP":
            temp_alin = cubic_parabola_line(c_xi, c_yi, c_ti, alin_lens[i], alin_rads[i], alin_rade[i], alin_lens[i])
        else:
            temp_alin = (c_xi, c_yi, c_ti)

        alin_x_end[i] = temp_alin[0]
        alin_y_end[i] = temp_alin[1]
        alin_t_end[i] = temp_alin[2]
        
        if i == 0:
            alin_acc.append(alin_lens[i])
        else:
            alin_acc.append(alin_acc[i-1] + alin_lens[i])

    results = []
    
    for station in stations:
        # Determine which alignment block this station belongs to
        block_idx = -1
        for j in range(len(alin_acc)):
            if station <= alin_acc[j] or math.isclose(station, alin_acc[j], rel_tol=1e-5):
                block_idx = j
                break
                
        if block_idx == -1:
            # Station is outside the defined alignment length
            results.append({"station": station, "x": 0.0, "y": 0.0, "angle": 0.0, "valid": False})
            continue
            
        # Calculate local length within the block
        local_len = station if block_idx == 0 else station - alin_acc[block_idx - 1]
        
        # Start coordinates of current block
        c_xi = xi[0] if block_idx == 0 else alin_x_end[block_idx - 1]
        c_yi = yi[0] if block_idx == 0 else alin_y_end[block_idx - 1]
        c_ti = ti[0] if block_idx == 0 else alin_t_end[block_idx - 1]
        
        seg_type = alin_types[block_idx]
        
        if seg_type == "ST":
            temp_alin = straight_line(c_xi, c_yi, c_ti, local_len)
        elif seg_type == "AR":
            temp_alin = arc_line(c_xi, c_yi, c_ti, local_len, alin_rads[block_idx])
        elif seg_type == "CL":
            temp_alin = clothoid_line(c_xi, c_yi, c_ti, local_len, alin_rads[block_idx], alin_rade[block_idx], alin_lens[block_idx])
        elif seg_type == "CP":
            temp_alin = cubic_parabola_line(c_xi, c_yi, c_ti, local_len, alin_rads[block_idx], alin_rade[block_idx], alin_lens[block_idx])
        else:
            temp_alin = (c_xi, c_yi, c_ti)
            
        results.append({
            "station": station,
            "x": temp_alin[0],
            "y": temp_alin[1],
            "angle": temp_alin[2],
            "valid": True
        })

    return results
