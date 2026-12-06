#!/usr/bin/env python3
"""
Build the final project dataset: the EU/EEA+ AS-level graph.

Project layout (paths are resolved relative to this file, so it works from any cwd):
    project/
      data/raw/        <- inputs: *.as-rel2.txt.bz2, delegated-ripencc-extended-latest,
                          optionally *.as-org2info.txt.gz
      data/processed/  <- outputs (created if missing)
      scripts/         <- this file
      docs/

Usage (from the project folder):
    python3 scripts/build_dataset.py [--two-core]
Everything else is auto-detected in data/raw/ (newest as-rel2 file wins). Override with
    --asrel FILE --deleg FILE [--asorg FILE] [--out DIR]

Outputs (default: data/processed/):
    nodes.csv         one row per AS (Id, Label, country, degree, n_providers, ...)
    edges.csv         one row per business relationship (Source, Target, Type, rel, src)
    graph.graphml     undirected projection with the same attributes (NetworkX/igraph)
    build_stats.json  provenance + counts, to quote in the report

edges.csv follows Gephi's convention: Type = Directed for provider->customer
(Source is the provider) and Undirected for peering, so Gephi imports the
mixed graph as-is.

Needs: pip install networkx
"""
import argparse, bz2, csv, glob, gzip, json, os, sys
from collections import Counter, defaultdict
import networkx as nx

# EU27 + EEA (IS, LI, NO) + UK + CH. AX (Aland) is part of Finland/EU.
# "EU" is not a country but a code RIPE uses for pan-European registrations
# (382 ASNs, many of them old transit carriers such as AS1257 Tele2 and
# AS1273 Vodafone). Leaving it out silently dropped those carriers from the
# graph, so it is kept and treated as its own pseudo-country in the analysis.
# Deliberately NOT included: RU UA BY MD (dropped by design), the Western Balkans,
# TR, and territories outside the EU such as FO GI GG JE IM.
REGION = set("""
AT BE BG HR CY CZ DK EE FI FR DE GR HU IE IT LV LT LU MT NL PL PT RO SK SI ES SE
IS LI NO GB CH AX EU
""".split())

MAX_NODES = 20_000  # limit stated in the project brief

DATA_DIR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "data"))
RAW_DIR = os.path.join(DATA_DIR, "raw")


def newest(pattern):
    """Newest file in data/raw/ matching a glob pattern (file names start with YYYYMMDD), or None."""
    hits = sorted(glob.glob(os.path.join(RAW_DIR, pattern)))
    return hits[-1] if hits else None


def open_any(path):
    if path.endswith(".bz2"):
        return bz2.open(path, "rt", encoding="utf-8", errors="replace")
    if path.endswith(".gz"):
        return gzip.open(path, "rt", encoding="utf-8", errors="replace")
    return open(path, "rt", encoding="utf-8", errors="replace")


def read_delegations(path):
    """ASN -> country code, for allocated/assigned ASNs in REGION.

    Record format: registry|cc|type|start|value|date|status[|extensions]
    For type 'asn', `start` is the first AS number and `value` the count of
    consecutive ASNs in the record, so ranges are expanded.
    """
    asn_cc = {}
    with open_any(path) as f:
        for line in f:
            if line.startswith("#"):
                continue
            p = line.rstrip("\n").split("|")
            if len(p) < 7 or p[2] != "asn":
                continue
            cc, start, count, status = p[1], p[3], p[4], p[6]
            if cc in REGION and status in ("allocated", "assigned"):
                s = int(start)
                for a in range(s, s + int(count)):
                    asn_cc[a] = cc
    return asn_cc


def read_asrel(path, asn_cc):
    """Return {(lo, hi): (a, b, rel, src)} for links with both ends in region.

    Cleanup: skips comments, self-loops and malformed lines; the 4th field says how
    CAIDA inferred the link ('bgp' = seen in BGP paths, 'mlp' = inferred from IXP
    route-server data, or both) and is kept as `src`; duplicates are collapsed; if the
    same pair shows up with conflicting types, provider->customer wins.
    """
    links, stats = {}, Counter()
    with open_any(path) as f:
        for line in f:
            if line.startswith("#") or not line.strip():
                continue
            p = line.strip().split("|")
            try:
                a, b, rel = int(p[0]), int(p[1]), int(p[2])
                src = p[3] if len(p) > 3 else ""
            except (ValueError, IndexError):
                stats["malformed"] += 1
                continue
            stats["total"] += 1
            if a == b:
                stats["self_loop"] += 1
                continue
            if a not in asn_cc or b not in asn_cc:
                continue
            if rel not in (-1, 0):
                stats["unknown_rel"] += 1
                continue
            key = (min(a, b), max(a, b))
            if key in links:
                stats["duplicate"] += 1
                if links[key][2] == 0 and rel == -1:   # p2c beats p2p
                    links[key] = (a, b, rel, src)
                    stats["conflict_resolved"] += 1
                continue
            links[key] = (a, b, rel, src)
    return links, stats


def read_asorg(path):
    """Optional CAIDA AS Organizations file -> {asn: (org_id, org_name)}.

    The file has two sections, each announced by a '# format:' comment:
        aut|changed|aut_name|org_id|opaque_id|source
        org_id|changed|name|country|source
    Returns {} (with a warning) if those headers are not found.
    """
    auts, orgs, section = {}, {}, None
    with open_any(path) as f:
        for line in f:
            line = line.rstrip("\n")
            if line.startswith("# format:"):
                section = "aut" if line.split(":", 1)[1].lstrip().startswith("aut|") else (
                    "org" if line.split(":", 1)[1].lstrip().startswith("org_id|") else None)
                continue
            if line.startswith("#") or not line:
                continue
            p = line.split("|")
            if section == "aut" and len(p) >= 4 and p[0].isdigit():
                auts[int(p[0])] = p[3]
            elif section == "org" and len(p) >= 3:
                orgs[p[0]] = p[2]
    if not auts:
        print("WARNING: no AS entries parsed from --asorg; check the '# format:' header lines", file=sys.stderr)
    return {a: (o, orgs.get(o, "")) for a, o in auts.items()}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--asrel", default=newest("*as-rel2.txt*"))
    ap.add_argument("--deleg", default=newest("delegated-ripencc-extended-latest*"))
    ap.add_argument("--asorg", default=newest("*as-org2info*"))
    ap.add_argument("--two-core", action="store_true",
                    help="drop degree-1 stub ASes iteratively (2-core). Use only if the graph is over the node limit.")
    ap.add_argument("--out", default=os.path.join(DATA_DIR, "processed"))
    a = ap.parse_args()
    if not a.asrel or not a.deleg:
        sys.exit(f"Missing input: need an *as-rel2.txt* and a delegated-ripencc-extended-latest file in {RAW_DIR}")
    print(f"Inputs: {os.path.basename(a.asrel)} | {os.path.basename(a.deleg)} | "
          f"{os.path.basename(a.asorg) if a.asorg else 'no AS Organizations file (org columns stay empty)'}")

    asn_cc = read_delegations(a.deleg)
    print(f"ASNs registered in EU/EEA+ ({len(REGION)} country codes): {len(asn_cc):,}")

    links, st = read_asrel(a.asrel, asn_cc)
    print(f"CAIDA links read: {st['total']:,} | in region: {len(links):,} | "
          f"dup {st['duplicate']} (conflicts {st['conflict_resolved']}), self-loops {st['self_loop']}, malformed {st['malformed']}")

    # Build the undirected skeleton to find the largest connected component.
    U = nx.Graph()
    for (lo, hi), (x, y, rel, _src) in links.items():
        U.add_edge(x, y)
    n_before, e_before = U.number_of_nodes(), U.number_of_edges()
    lcc = max(nx.connected_components(U), key=len)
    keep = set(lcc)
    steps = [f"in-region graph: {n_before} nodes, {e_before} edges",
             f"largest connected component: {len(keep)} nodes"]

    if a.two_core:
        keep = set(nx.k_core(U.subgraph(keep), 2).nodes)
        steps.append(f"2-core of the LCC: {len(keep)} nodes")
    if not keep:
        sys.exit("Nothing left after filtering; check the input files.")

    # Final typed edge list restricted to the kept nodes.
    edges = [(x, y, rel, src) for (x, y, rel, src) in links.values() if x in keep and y in keep]
    prov, cust, peer = defaultdict(int), defaultdict(int), defaultdict(int)
    for x, y, rel, _src in edges:
        if rel == -1:      # x is provider of y
            cust[x] += 1
            prov[y] += 1
        else:
            peer[x] += 1
            peer[y] += 1

    org = read_asorg(a.asorg) if a.asorg else {}

    os.makedirs(a.out, exist_ok=True)
    node_rows = []
    for n in sorted(keep):
        node_rows.append({
            "Id": n, "Label": f"AS{n}", "country": asn_cc[n],
            "degree": prov[n] + cust[n] + peer[n],
            "n_providers": prov[n], "n_customers": cust[n], "n_peers": peer[n],
            "org_id": org.get(n, ("", ""))[0], "org_name": org.get(n, ("", ""))[1],
        })
    with open(os.path.join(a.out, "nodes.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(node_rows[0].keys()))
        w.writeheader()
        w.writerows(node_rows)

    with open(os.path.join(a.out, "edges.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Source", "Target", "Type", "rel", "src"])
        for x, y, rel, src in sorted(edges):
            w.writerow([x, y, "Directed" if rel == -1 else "Undirected", "p2c" if rel == -1 else "p2p", src])

    G = nx.Graph()
    for r in node_rows:
        G.add_node(r["Id"], **{k: v for k, v in r.items() if k != "Id"})
    for x, y, rel, src in edges:
        # For p2c, remember direction (provider -> customer) as attributes.
        G.add_edge(x, y, rel="p2c" if rel == -1 else "p2p", src=src,
                   provider=x if rel == -1 else 0, customer=y if rel == -1 else 0)
    nx.write_graphml(G, os.path.join(a.out, "graph.graphml"))

    n_p2c = sum(1 for _, _, r, _s in edges if r == -1)
    stats = {
        "asrel_file": os.path.basename(a.asrel), "deleg_file": os.path.basename(a.deleg),
        "asorg_file": os.path.basename(a.asorg) if a.asorg else None,
        "region_country_codes": sorted(REGION), "two_core_applied": a.two_core,
        "pipeline": steps, "nodes": len(node_rows), "edges": len(edges),
        "edges_p2c": n_p2c, "edges_p2p": len(edges) - n_p2c,
        "edges_by_rel_and_src": {f"{'p2c' if r == -1 else 'p2p'}|{s}": c
                                 for (r, s), c in Counter((r, s) for _, _, r, s in edges).most_common()},
        "countries": dict(Counter(r["country"] for r in node_rows).most_common()),
        "asrel_parse": dict(st),
    }
    with open(os.path.join(a.out, "build_stats.json"), "w", encoding="utf-8") as f:
        json.dump(stats, f, indent=2)

    print("\n".join("  " + s for s in steps))
    print(f"FINAL: {len(node_rows):,} nodes, {len(edges):,} edges ({n_p2c:,} p2c, {len(edges)-n_p2c:,} p2p) -> {a.out}/")
    if len(node_rows) > MAX_NODES:
        print(f"WARNING: {len(node_rows):,} nodes is over the {MAX_NODES:,} limit. Re-run with --two-core "
              f"(and say so in the report) or ask the professor.", file=sys.stderr)


if __name__ == "__main__":
    main()
