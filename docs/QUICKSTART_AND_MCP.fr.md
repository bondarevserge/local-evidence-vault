[English](QUICKSTART_AND_MCP.md) · **Français**

# Prise en main et configuration MCP

Toutes les commandes s'exécutent sous la forme `python3 -m evidence_vault COMMANDE` (ou `evidence-vault COMMANDE` après `pip install .`). La racine du coffre-fort est donnée par `--root`, à défaut par `$EVIDENCE_VAULT_ROOT`, à défaut par le répertoire courant. L'option `--json` produit une sortie exploitable par machine pour toute commande. Les messages de l'outil sont en anglais.

## 1. Constituer un coffre-fort

```sh
python3 -m evidence_vault init mon-coffre
cd mon-coffre
# placer les fichiers sources n'importe où sous la racine ; ils ne sont jamais modifiés
python3 -m evidence_vault add sources/decret.pdf --id D1 --lane reglementation --classification decret --fulltext-allowed
python3 -m evidence_vault add sources/contrat.pdf --id C1 --lane finances --source-status confidentiel
python3 -m evidence_vault index
```

La commande `add` calcule l'empreinte SHA-256 du fichier en flux continu et ajoute une notice à `catalogue.json` :

```json
{"id": "D1", "lane": "reglementation", "path": "sources/decret.pdf", "sha256": "…64 caractères hexadécimaux…",
 "bytes": 48213, "classification": "decret", "source_status": "unreviewed", "fulltext_allowed": true}
```

Elle refuse les identifiants en double, les chemins situés hors de la racine, les fichiers placés dans `.vault-state/`, le fichier `catalogue.json` lui-même et, en cas de modification manuelle du catalogue, les valeurs `sha256` ou `bytes` mal formées ainsi qu'un champ `fulltext_allowed` qui ne serait pas un booléen JSON. Sans `--fulltext-allowed`, une pièce est **limitée aux métadonnées** : elle est cataloguée et vérifiée, jamais indexée, et son texte n'est jamais affiché. C'est le pare-feu de droits d'auteur et de confidentialité (`fulltext_allowed: false` par défaut).

La commande `index` reconstruit l'index SQLite jetable dans `.vault-state/`, après avoir revérifié chaque fichier. Formats pris en charge et localisateurs structurels exacts (`p. N`, `feuille N (« Nom »)`, notes de bas de page et hyperliens OOXML) correspondants, affichés tels que l'outil les produit :

| Format | Exemples de localisateurs |
|---|---|
| PDF | `p. 3 block 2` (page 3, bloc 2) |
| XLSX | `sheet 2 ("Allocations") row 14` (feuille 2 « Allocations », ligne 14) |
| DOCX | `para 12`, `table 1 row 2 col 3`, `footnote 1`, `endnote 2` ; cibles des hyperliens conservées avec le passage |
| ZIP | `zip member "notes/minutes.txt" line 1-4` (traversée de chemin, noms en double, archives imbriquées et membres surdimensionnés refusés ou ignorés avec avertissement) |
| HTML | `block 7` |
| CSV / TSV | `row 41` |
| JSON | `$.items[3].title` |
| JSONL | `line 9 $.title` |
| Markdown / texte | `line 120-134` |

Un fichier dont aucun texte ne peut être extrait (par exemple une numérisation composée uniquement d'images) est enregistré comme `omitted`, avec le motif, et figure dans chaque pied de page de couverture.

## 2. Rechercher, extraire, auditer

```sh
python3 -m evidence_vault search 'subvention "production support"'
python3 -m evidence_vault search 'alloc*' --limit 50
python3 -m evidence_vault extract D1 --locator "p. 2"
python3 -m evidence_vault coverage
python3 -m evidence_vault audit
```

Les requêtes acceptent des mots (conjonction implicite), des `"expressions exactes"`, `OR` et `préfixe*`. La saisie est réécrite en une expression FTS5 sûre : filtres de colonne, `NEAR`, `NOT`, `^` ou parenthèses saisis dans une requête sont traités comme du texte et jamais exécutés. Le fichier source de chaque résultat est de nouveau haché avant affichage ; si le fichier a changé depuis son catalogage, la recherche s'interrompt avec le code de sortie 3. La commande `extract` appliquée à une pièce limitée aux métadonnées se termine avec le code 4, sauf option `--allow-restricted` pour une lecture locale.

## 3. Journal des anomalies

```sh
python3 -m evidence_vault issue-add D1 --kind date-conflict --locator "p. 2" --note "La date de signature diffère de celle du registre"
python3 -m evidence_vault issues --status open
python3 -m evidence_vault issue-review I1 --status resolved --note "Inscription au registre corrigée après nouvelle vérification"
```

Les anomalies sont ajoutées à `.vault-state/issues.jsonl`. Les sources ne sont jamais modifiées.

## 4. Graphe des allégations (`verify-claims`)

```sh
python3 -m evidence_vault verify-claims sources.csv claims_edges.csv --captures captures --csv-out rapport.csv
```

`sources.csv` : `id`, puis soit `path` (relatif au dossier des captures) accompagné de son `sha256`, soit `record_id` (identifiant du catalogue) ; champs facultatifs `date`, `url`.

`claims_edges.csv` : `edge_id`, `subject`, `relation` (`wasDerivedFrom` | `wasAttributedTo` | `wasQuotedFrom`), `object`, `date`, `prefix`, `exact`, `suffix`, `speaker`, `url`, `observed`, `does_not_establish`, `counterexample`.

Contrôles et codes associés, qui mettent en œuvre l'ancrage déterministe W3C `TextQuoteSelector` à occurrence unique (`count == 1`) et graphe acyclique de provenance `PROV-DM` : la citation doit s'ancrer une seule fois après normalisation des espaces et du balisage (`QUOTE_AMBIGUOUS`, `QUOTE_NOT_FOUND`) ; une citation dont le texte exact n'existe que dans un autre contexte est signalée comme déplacée (`QUOTE_CONTEXT_MISMATCH`) ; cycles de dérivation (`PROV_CYCLE`) ; plusieurs éléments remontant tous à une même source racine (`ECHO_SINGLE_ROOT`) ; élément dérivé daté d'avant sa source (`CHRONOLOGY` ; le même jour est admis, les horodatages sont comparés en UTC, ceux dépourvus de fuseau sont signalés `NAIVE_TIMESTAMP`) ; citation située dans le tour de parole d'un autre locuteur que celui indiqué (`SPEAKER_MISMATCH`, `SPEAKER_CONFLICT`) ; paramètres de suivi (`utm_*`, `fbclid`, `ysclid`) dans les URL (`URL_HYGIENE`) ; source dont le contenu ne correspond plus à son `sha256` (`SOURCE_INTEGRITY`) ; cellules d'entrée qu'un tableur exécuterait comme formules (`CSV_FORMULA_CELL` ; le rapport `--csv-out` les neutralise). L'option `--observed-only` limite le contrôle aux arêtes marquées comme directement observées. Chaque arête doit renseigner `does_not_establish` et `counterexample`, ou indiquer « none found » (`MISSING_DOES_NOT_ESTABLISH`, `MISSING_COUNTEREXAMPLE`).

## 5. Conservation et dérive

```sh
python3 -m evidence_vault compare D1 sources/decret_v2.pdf
python3 -m evidence_vault coverage D1 --against D2 D3
```

`compare` signale l'identité octet par octet, les différences passage par passage, les URL perdues ou ajoutées, les nombres et dates modifiés, les glissements de verbes d'attribution et les inversions de négation EN/FR/RU, sans recours à un modèle de langage. `coverage A --against …` renvoie `byte_identical_verified`, `extracted_content_matches_review_required` ou `preservation_not_established`. La comparaison d'une pièce avec elle-même est refusée. Aucune de ces commandes n'autorise la suppression d'un fichier.

## 6. Journaux de conversation avec des assistants d'IA

```sh
python3 -m evidence_vault ingest-chats exports/conversations.json exports/claude.md exports/session.jsonl --exclude-keyword "Projet Faucon"
python3 -m evidence_vault cross-examine --models claude chatgpt
```

Les formats sont détectés automatiquement : `conversations.json` de ChatGPT, `conversations.json` ou transcriptions Markdown de Claude.ai, `*.jsonl` de Claude Code et de Codex CLI. Les chemins d'utilisateur locaux, les adresses électroniques, les secrets ayant la forme de jetons et les mots-clés indiqués sont masqués avant toute écriture dans `.vault-state/chats.jsonl`. La commande `cross-examine` assure le contre-interrogatoire hors ligne des journaux multi-modèles (ChatGPT, Claude, Codex) : la convergence entre modèles ne constitue jamais une preuve primaire. Elle extrait des messages des assistants les citations, nombres, dates et URL, et classe chaque assertion :

| Classe | Signification |
|---|---|
| `VERIFIED_PRIMARY` | étayée par un passage vérifié du coffre-fort, avec localisateur exact |
| `CONVERGENT_UNVERIFIED` | au moins deux modèles concordent, aucun passage primaire ne l'étaye |
| `CONFLICT_RESOLVED_BY_PRIMARY` | les modèles divergent et un passage primaire tranche |
| `NUMERIC_OR_NEGATION_DRIFT` | le contexte source existe, mais un nombre, une date ou une négation a été modifié |
| `UNVERIFIABLE_METADATA_ONLY_OR_OMITTED` | la pièce concernée est limitée aux métadonnées ou n'a pas été extraite |
| `UNVERIFIED_SINGLE_MODEL` | un seul modèle, aucun étai primaire |

## 7. Serveur MCP

```sh
python3 -m evidence_vault mcp --root <CHEMIN-ABSOLU-DU-COFFRE>
```

Le serveur échange en JSON-RPC 2.0 sur l'entrée et la sortie standard, accepte les messages délimités par saut de ligne comme les trames `Content-Length`, et négocie le protocole `2025-03-26` ou `2024-11-05`. Outils :

| Outil | Fonction |
|---|---|
| `vault_status` | état et pied de page de couverture |
| `vault_search` | recherche ; chaque résultat revérifié ; `coverage_footer` toujours inclus |
| `vault_extract` | passages d'une pièce avec localisateurs (refusé pour les pièces limitées aux métadonnées) |
| `vault_compare` | rapport de dérive entre deux pièces ou fichiers situés sous la racine |
| `vault_verify_claims` | `verify-claims` sur des fichiers situés sous la racine |
| `vault_cross_examine` | contre-interrogatoire des conversations ingérées |
| `vault_add_issue` | ajout au journal des anomalies |

Les chemins transmis aux outils sont résolus à l'intérieur de la racine du coffre-fort ; tout chemin qui en sort est refusé.

Dans les extraits ci-dessous, remplacer `<CHEMIN-ABSOLU-DU-DEPOT>` par le dossier qui contient `evidence_vault/` et `<CHEMIN-ABSOLU-DU-COFFRE>` par la racine du coffre-fort. Après `pip install .`, on peut utiliser `"command": "evidence-vault", "args": ["mcp", "--root", "…"]` et supprimer `PYTHONPATH`. Sous Windows, remplacer `python3` par `python`.

### Claude Desktop (`claude_desktop_config.json`)

```json
{
  "mcpServers": {
    "evidence-vault": {
      "command": "python3",
      "args": ["-m", "evidence_vault", "mcp", "--root", "<CHEMIN-ABSOLU-DU-COFFRE>"],
      "env": {"PYTHONPATH": "<CHEMIN-ABSOLU-DU-DEPOT>"}
    }
  }
}
```

### Claude Code

```sh
claude mcp add evidence-vault --env PYTHONPATH=<CHEMIN-ABSOLU-DU-DEPOT> -- python3 -m evidence_vault mcp --root <CHEMIN-ABSOLU-DU-COFFRE>
```

### Codex CLI (`~/.codex/config.toml`)

```toml
[mcp_servers.evidence-vault]
command = "python3"
args = ["-m", "evidence_vault", "mcp", "--root", "<CHEMIN-ABSOLU-DU-COFFRE>"]
env = { PYTHONPATH = "<CHEMIN-ABSOLU-DU-DEPOT>" }
```

### Cursor (`.cursor/mcp.json` dans le projet, ou fichier `mcp.json` global)

```json
{
  "mcpServers": {
    "evidence-vault": {
      "command": "python3",
      "args": ["-m", "evidence_vault", "mcp", "--root", "<CHEMIN-ABSOLU-DU-COFFRE>"],
      "env": {"PYTHONPATH": "<CHEMIN-ABSOLU-DU-DEPOT>"}
    }
  }
}
```

Les formats de configuration évoluent d'une version de client à l'autre ; en cas de difficulté, se reporter à la documentation du client concerné.

### Vérification manuelle

```sh
printf '%s\n' \
 '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"check","version":"0"}}}' \
 '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' \
 | python3 -m evidence_vault mcp --root <CHEMIN-ABSOLU-DU-COFFRE>
```
