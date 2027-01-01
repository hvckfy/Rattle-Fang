"""Exact source and named proof inventories of pinned Rattle std crates.

The seven Git subtrees at 3237c1496bb7566637d2bacf51c67d8c984d4e56
were independently read recursively and SHA-1 tree-reconstructed. Count and
SHA-256 of compact JSON of sorted relative paths bind the exact inventory.
For named AnTT inputs, the hashed rows are flag, selector name, and relative
file path separated by a tab. No graph-selected subset can define this pin.
"""
import hashlib
import json

PINNED = {
  "access": {
    "tree": "571e97f4c1367177e654bba9576ef88b7995b5ed",
    "rt": {
      "count": 1,
      "sha256": "433236202f0a14cb9235327500ed732ecc9203e9fc557b08077ad85a64c25074"
    },
    "contracts": {
      "count": 8,
      "sha256": "735463e514171b0d97eeeb01281c5a946f7b0dd5dae3651ff1ee93ff5ad54e4e"
    },
    "theorem": {
      "count": 0,
      "sha256": "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945"
    }
  },
  "alloc": {
    "tree": "73e56c5efe969ac829d6697d6ca79561462350bc",
    "rt": {
      "count": 40,
      "sha256": "0a2159ff7872904908a03d6c53488fe6232e993414d95c932570b4a615903c3e"
    },
    "contracts": {
      "count": 37,
      "sha256": "78b0349954c7a5381336446cf1cbe3b88b272cec966ad2a791d4eb63f85dbe2b"
    },
    "theorem": {
      "count": 75,
      "sha256": "7ab44aef259e2eacb7ac90a9e6ae7f8db28682e910266c71815952ce7ed28158"
    }
  },
  "core": {
    "tree": "79ad417c173861f0bb7551564ea7ca685fd10d62",
    "rt": {
      "count": 394,
      "sha256": "1a5c4af2448aef779d599eb877e2d894bfd16cce77711927a5e4e348606d4964"
    },
    "contracts": {
      "count": 335,
      "sha256": "e2ecdc89e20c2d6d53bd551f1d175f2dfbeb4fa0422b61b6d9af87d40f7dbb03"
    },
    "theorem": {
      "count": 641,
      "sha256": "fadbeba2ef46cc374e0f24ca901d1a23818a8632c7536238a9c0f52d258a6e03"
    }
  },
  "global": {
    "tree": "6045d95b9b1aeda9f457d6cb1137b357daafcf34",
    "rt": {
      "count": 1,
      "sha256": "433236202f0a14cb9235327500ed732ecc9203e9fc557b08077ad85a64c25074"
    },
    "contracts": {
      "count": 3,
      "sha256": "48d867db917eaafa191e9c1d5f091c3ff61e9cbe2ae7c5255de84f6b8eb3a97a"
    },
    "theorem": {
      "count": 1,
      "sha256": "9de0aae2e93732b0a84e97673b263c69e1f8f878e584f2620bca32f25e3e59b5"
    }
  },
  "heap": {
    "tree": "6ff9cc2adccea30d612ac3d0652be4ce300cd655",
    "rt": {
      "count": 28,
      "sha256": "192dcfa0a0a6253b522a98014b689081cfe7002789affd5a3ef6f8aafd35afcd"
    },
    "contracts": {
      "count": 28,
      "sha256": "4a115408685940458547e27d20103c83b87e970849f8e2e38e371f683218309d"
    },
    "theorem": {
      "count": 125,
      "sha256": "93b4292e3a16894bd68c14eaf0765923cce8639597229b4bb8ccbb1bdf95a244"
    }
  },
  "os": {
    "tree": "ee5e26022868e2b16ba057fe3ef3a5dbb8c98d08",
    "rt": {
      "count": 8,
      "sha256": "e46001ec422319e0f891aec4975f5b7175f0a5f31b1a954c7dc99cc4f1fe17b6"
    },
    "contracts": {
      "count": 32,
      "sha256": "d051eb8b973a27bf06f35cc33fc48aad69473a7c18373639f04107ada1feb88b"
    },
    "theorem": {
      "count": 33,
      "sha256": "d906a2749704eb50affae389a0209a6cc224c06d61b68db08b85bd056ecbcaad"
    }
  },
  "std": {
    "tree": "073752e7f7fffea469c1f4867d7422de0ecc274a",
    "rt": {
      "count": 336,
      "sha256": "9e8fd30a0c112e75990e92c195b63b4024a4fb0bbfb25f13ce7ef271eb83a580"
    },
    "contracts": {
      "count": 137,
      "sha256": "d1522412a14997ba07c181a24644e92d2addf46008c53bc6b53524b80da1f6c8"
    },
    "theorem": {
      "count": 401,
      "sha256": "a6466dd69e50c2b639960473ba4c8e546862fde9456d4aab56bd9d7191716515"
    }
  }
}

def check(role, category, words):
    selected = list(words)
    expected = PINNED[role][category]
    if (len(selected) != len(set(selected)) or len(selected) != expected["count"] or
            hashlib.sha256(json.dumps(sorted(selected), separators=(",", ":"), ensure_ascii=False).encode()).hexdigest() != expected["sha256"]):
        raise AssertionError("wrong exact pinned standard source/proof inventory: " + role + "/" + category)
