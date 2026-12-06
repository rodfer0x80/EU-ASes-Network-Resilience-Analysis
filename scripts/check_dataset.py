#!/usr/bin/env python3
"""
Sanity check for the EU/EEA+ AS graph (same country filter as build_dataset.py).

Usage (from the project folder; inputs are auto-detected in data/raw/):
    python3 scripts/check_dataset.py
    python3 scripts/check_dataset.py FILE.as-rel2.txt.bz2 delegated-ripencc-extended-latest

Does three things:
  1. Reads the RIPE delegation file and collects every AS number whose
     country code is in REGION (defined in build_dataset.py).
  2. Reads the CAIDA as-rel2 file and keeps only links with BOTH ends European.
  3. Builds the graph and prints the numbers the proposal depends on:
     node/edge counts (is it under 20K?), largest connected component,
     p2c vs p2p split and the top-10 ASes by degree.
Needs: pip install networkx
"""
import bz2, glob, gzip, os, sys
from collections import Counter
import networkx as nx

# Single source of truth for the country list: REGION in build_dataset.py
# (EU27 + EEA + UK + CH; RU/UA/BY/MD and the rest are out). Edit it there.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from build_dataset import REGION as EUROPE


def open_any(path):
    """Open plain, .bz2 or .gz files as text."""
    if path.endswith(".bz2"):
        return bz2.open(path, "rt")
    if path.endswith(".gz"):
        return gzip.open(path, "rt")
    return open(path, "rt")


def european_asns(delegation_path):
    """Return the set of ASNs registered under a European country code.

    Delegation lines look like:  registry|cc|type|start|value|date|status|...
    For type == 'asn', `start` is the first AS number and `value` how many
    consecutive ASNs the record covers (so we must expand the range).
    """
    asns = set()
    with open_any(delegation_path) as f:
        for line in f:
            if line.startswith("#"):
                continue
            parts = line.rstrip("\n").split("|")
            if len(parts) < 7 or parts[2] != "asn":
                continue
            cc, start, count, status = parts[1], parts[3], parts[4], parts[6]
            if cc in EUROPE and status in ("allocated", "assigned"):
                s = int(start)
                asns.update(range(s, s + int(count)))
    return asns


def build_graph(asrel_path, asns):
    """Directed graph: provider->customer edges (rel -1) and peering stored as
    two opposite edges (rel 0) so one DiGraph holds everything; the edge
    attribute 'rel' keeps the type. Use G.to_undirected() for the rest."""
    G = nx.DiGraph()
    kept = total = 0
    with open_any(asrel_path) as f:
        for line in f:
            if line.startswith("#"):
                continue
            # p2p lines carry a 4th field (source) -> only take the first 3
            f3 = line.strip().split("|")[:3]
            if len(f3) < 3 or not all(x.lstrip("-").isdigit() for x in f3):
                continue  # skip malformed lines
            total += 1
            a, b, rel = (int(x) for x in f3)
            if a in asns and b in asns:
                kept += 1
                if rel == -1:
                    G.add_edge(a, b, rel="p2c")
                else:
                    G.add_edge(a, b, rel="p2p")
                    G.add_edge(b, a, rel="p2p")
    return G, kept, total


def main(asrel_path, delegation_path):
    asns = european_asns(delegation_path)
    print(f"European ASNs in delegation file: {len(asns):,}")

    G, kept, total = build_graph(asrel_path, asns)
    U = G.to_undirected()
    print(f"CAIDA links total: {total:,} | both ends European: {kept:,}")
    print(f"Graph: {U.number_of_nodes():,} nodes, {U.number_of_edges():,} edges "
          f"(limit in the brief: 20,000 nodes)")

    lcc = max(nx.connected_components(U), key=len)
    print(f"Connected components: {nx.number_connected_components(U):,} | "
          f"largest = {len(lcc):,} nodes ({len(lcc)/U.number_of_nodes():.1%})")

    types = Counter(d["rel"] for _, _, d in G.edges(data=True))
    print(f"Edge types (directed count): p2c={types['p2c']:,}, p2p={types['p2p']//2:,} links")

    deg = dict(U.degree())
    print("Top-10 ASes by degree:", sorted(deg.items(), key=lambda x: -x[1])[:10])
    print(f"Mean degree {sum(deg.values())/len(deg):.2f}, max degree {max(deg.values())}")


if __name__ == "__main__":
    data = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "data", "raw")
    pick = lambda pat: (sorted(glob.glob(os.path.join(data, pat))) or [None])[-1]
    if len(sys.argv) == 3:
        main(sys.argv[1], sys.argv[2])
    elif len(sys.argv) == 1 and pick("*as-rel2.txt*") and pick("delegated-ripencc-extended-latest*"):
        main(pick("*as-rel2.txt*"), pick("delegated-ripencc-extended-latest*"))
    else:
        sys.exit(__doc__)
