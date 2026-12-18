[English](README.md) · **Français**

# local-evidence-vault v0.1.0

`local-evidence-vault` est un coffre-fort local de preuves documentaires sans base vectorielle. Il catalogue des fichiers sources sans jamais les modifier et procède à une vérification cryptographique SHA-256 en flux continu à chaque occurrence : l'empreinte d'un fichier est recalculée chaque fois qu'un passage en est restitué. Il fournit des localisateurs structurels exacts (`p. N`, `feuille N (« Nom »)`, notes de bas de page et hyperliens OOXML) et clôt chaque recherche par un pied de page calculé de couverture négative (périmètre exclu, erreurs d'extraction ou pièces limitées aux métadonnées). Python, bibliothèque standard uniquement, version 3.10 et suivantes.

Auteur : Sergei Bondarev · Kulturell Fredsstrategi Bondarev Nordic Lab (Helsinki, Finlande · numéro d'entreprise `3560780-6`) · ORCID `https://orcid.org/0009-0001-6912-7216`

Licence : MIT ([LICENSE](LICENSE)).

## Objet

Le travail de recherche et d'analyse des politiques publiques passe de plus en plus par des assistants d'intelligence artificielle et par la recherche par mots-clés. Les deux échouent de la même manière, sans bruit : une citation qui s'est écartée de sa source, un chiffre modifié d'une version à l'autre, trois médias qui reprennent un seul communiqué, un document jamais interrogé mais déclaré « introuvable ». L'outil ne tranche pas la question de la vérité. Il rend ces défaillances visibles et vérifiables sur le poste du chercheur, sans transmettre aucun document à l'extérieur.

## Les cinq piliers

| Pilier | Commandes | Garanties |
|---|---|---|
| 1. Coffre-fort | `init`, `add`, `index`, `search`, `extract`, `coverage`, `status`, `audit`, `issue-add`, `issues`, `issue-review` | Sources en lecture seule ; état conservé dans `<racine>/.vault-state/`. Vérification cryptographique SHA-256 en flux continu à chaque occurrence (blocs de 64 Kio). Il applique un pare-feu de droits d'auteur et de confidentialité (`fulltext_allowed: false` par défaut). Chaque recherche comporte un `coverage_footer`. |
| 2. Allégations | `verify-claims` | Il repose sur l'ancrage déterministe W3C `TextQuoteSelector` à occurrence unique (`count == 1`) et graphe acyclique de provenance `PROV-DM` ; détection des citations déplacées ; contrôle des cycles, de l'écho d'une source racine unique, de la chronologie (UTC), de l'attribution des locuteurs, des paramètres de suivi dans les URL et de l'injection de formules CSV. Chaque arête doit préciser ce qu'elle n'établit pas et un contre-exemple. |
| 3. Conservation | `compare A B`, `coverage A --against B C` | Identité octet par octet, concordance du texte extrait (examen requis) ou conservation non établie. La comparaison d'une pièce avec elle-même est refusée. L'outil assure la détection sans jeton des inversions de négation (EN/FR/RU) et des dérives numériques, ainsi que des écarts de dates, d'URL et de verbes d'attribution. |
| 4. Journaux de conversation | `ingest-chats`, `cross-examine` | L'outil permet le contre-interrogatoire hors ligne des journaux multi-modèles (ChatGPT, Claude, Codex) : la convergence entre modèles ne constitue jamais une preuve primaire. Exports pris en charge : ChatGPT, Claude.ai (JSON et Markdown), Claude Code et Codex CLI, avec masquage des chemins locaux, des adresses électroniques et des secrets ayant la forme de jetons. |
| 5. MCP | `mcp` | Serveur MCP sur stdio (trames délimitées par saut de ligne et par `Content-Length` ; protocoles 2024-11-05 et 2025-03-26), sept outils. Voir [docs/QUICKSTART_AND_MCP.fr.md](docs/QUICKSTART_AND_MCP.fr.md). |

## Installation

Aucune dépendance. Depuis le dossier du dépôt :

```sh
python3 -m evidence_vault --version
```

Facultatif : `pip install .` ajoute la commande `evidence-vault`. Si `pdftotext` (Poppler) figure dans le `PATH`, il est utilisé pour les PDF ; à défaut, un lecteur PDF écrit avec la seule bibliothèque standard traite les flux de texte non compressés ou compressés en Flate. La variable `EVIDENCE_VAULT_NO_PDFTOTEXT=1` impose le lecteur intégré.

## Prise en main en une minute

```sh
python3 -m evidence_vault init mon-coffre
cd mon-coffre
cp ../pieces/rapport.docx ../pieces/budget.xlsx .
python3 -m evidence_vault add rapport.docx --id R1 --lane politique --fulltext-allowed
python3 -m evidence_vault add budget.xlsx --id B1 --lane finances      # métadonnées uniquement
python3 -m evidence_vault index
python3 -m evidence_vault search '"production support" OR allocation*'
python3 -m evidence_vault extract R1 --locator "footnote 1"
python3 -m evidence_vault audit
```

Une recherche affiche chaque résultat avec son localisateur et le préfixe de l'empreinte SHA-256 vérifiée, puis le pied de page calculé (sortie réelle sur un coffre synthétique de deux fichiers ; les messages de l'outil sont en anglais) :

```
query: "production support" OR allocation*  engine: fts5  hits: 1
[R1] report.docx :: para 1  (sha256 ok 79a5ba996805)
    The production support programme covers features.
-- coverage footer --
catalogued_total: 2
fulltext_indexed_count: 1
metadata_only_count: 1 ['B1']
omitted_or_errored_count: 0 []
Search covered only the fulltext-indexed records. Zero hits does not establish absence: metadata-only and omitted/errored records were not searched.
```

## Codes de sortie

| Code | Signification |
|---|---|
| 0 | succès, rien à signaler |
| 1 | constats (erreurs d'allégation, dérives, anomalies d'audit, assertions non vérifiées) |
| 2 | refus ou saisie invalide (`VaultError`) |
| 3 | atteinte à l'intégrité : un fichier ne correspond plus à son empreinte SHA-256 cataloguée |
| 4 | accès restreint : texte intégral demandé pour une pièce `fulltext_allowed: false` |

## Tests, banc d'essai, contrôle de propreté

```sh
python3 -m unittest discover -v
python3 benchmarks/eval_vault.py --format both
python3 tools/hygiene_scan.py
```

Le banc d'essai soumet l'outil et une méthode de référence naïve (découpage en segments et recherche de sous-chaînes) à sept pièges synthétiques construits à cet effet. Ses résultats ne portent que sur ces sept pièges ; ils ne constituent pas une mesure générale d'exactitude ou de performance. Le tableau obtenu pour cette version figure dans [docs/ARCHITECTURE_AND_BENCHMARKS.fr.md](docs/ARCHITECTURE_AND_BENCHMARKS.fr.md).

## Documentation

- [docs/QUICKSTART_AND_MCP.fr.md](docs/QUICKSTART_AND_MCP.fr.md) : commandes, formats d'entrée et configuration des clients MCP (Claude Desktop, Claude Code, Codex CLI, Cursor).
- [docs/ARCHITECTURE_AND_BENCHMARKS.fr.md](docs/ARCHITECTURE_AND_BENCHMARKS.fr.md) : conception, garanties et limites, banc d'essai.
- [SKILL.md](SKILL.md) (en anglais) : règles d'utilisation du coffre-fort par un agent d'intelligence artificielle.
- [CONTRIBUTING.md](CONTRIBUTING.md), [ROADMAP.md](ROADMAP.md) (en anglais).

## Limites

- Pas de reconnaissance optique de caractères. Les numérisations composées uniquement d'images sont enregistrées comme `omitted` et citées dans le pied de page ; elles ne sont jamais comptées en silence comme interrogées.
- Le mode de repli littéral (lorsque SQLite ne dispose pas de FTS5, ou avec `EVIDENCE_VAULT_DISABLE_FTS5=1`) recherche des sous-chaînes sans distinction de casse ; il ne segmente pas le texte en mots.
- Les contrôles de dérive et de négation sont lexicaux. Ils signalent des modifications à examiner par une personne ; ils ne se prononcent pas sur le sens.
- La version française de la documentation n'a pas été relue par un locuteur natif.
