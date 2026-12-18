[English](ARCHITECTURE_AND_BENCHMARKS.md) · **Français**

# Architecture, garanties et banc d'essai

## Principes de conception

1. **Les sources sont des preuves, jamais des fichiers de travail.** Le coffre-fort ouvre les fichiers sources en lecture seule. Tout ce qu'il écrit est consigné dans `<racine>/catalogue.json` (liste des notices) et dans `<racine>/.vault-state/` (index, journal des anomalies, conversations ingérées). La suppression de `.vault-state/` ne fait perdre que des éléments reconstructibles, à l'exception du journal des anomalies et des conversations ingérées.
2. **Aucune réponse sans empreinte fraîchement recalculée.** Un passage n'est affiché qu'après que son fichier a été de nouveau haché, au cours du même appel, et comparé à l'empreinte SHA-256 cataloguée : c'est la vérification cryptographique SHA-256 en flux continu à chaque occurrence. L'index est traité comme un cache susceptible d'être inexact.
3. **L'absence se calcule, elle ne se présume pas.** Chaque résultat de recherche comporte un pied de page calculé de couverture négative (périmètre exclu, erreurs d'extraction ou pièces limitées aux métadonnées), qui dénombre ce qui était interrogeable et nomme ce qui ne l'était pas.
4. **L'accès au texte suppose un choix explicite.** Le pare-feu de droits d'auteur et de confidentialité (`fulltext_allowed: false` par défaut) garantit que ces pièces sont cataloguées et vérifiées, mais jamais indexées, extraites ou citées.
5. **Ni vecteurs, ni appels à un modèle.** La recherche est lexicale (SQLite FTS5 avec `unicode61` et neutralisation des diacritiques, ou repli sur une recherche littérale de sous-chaînes). Les contrôles de dérive et de contre-interrogatoire sont des comparaisons déterministes de chaînes et de nombres. Rien ne quitte le poste de travail.
6. **La concordance ne vaut pas preuve.** La répétition d'une information par plusieurs médias ou par plusieurs modèles d'IA est signalée comme une convergence, jamais comme une corroboration.

## Modules

| Module | Rôle |
|---|---|
| `hashing.py` | SHA-256 en flux continu par blocs de 64 Kio ; entrées de plus de 64 Mio refusées |
| `catalogue.py` | chargement, validation et écriture de `catalogue.json` ; confinement des chemins ; refus de notices |
| `extractors.py` | lecteurs de formats et localisateurs structurels exacts (`p. N`, `feuille N (« Nom »)`, notes de bas de page et hyperliens OOXML) ; sous-processus `pdftotext` facultatif (délai de 60 s) avec repli sur un lecteur PDF de la bibliothèque standard ; plafonds ZIP et OOXML (8 Mio par membre, 32 Mio au total, 32 Mio par partie OOXML, 10 000 membres) |
| `ftsquery.py` | conversion des requêtes en expression FTS5 sûre |
| `store.py` | construction de l'index, recherche avec revérification à chaque résultat, pied de page de couverture, journal des anomalies, audit |
| `quote.py` | ancrage W3C `TextQuoteSelector` après normalisation des espaces et du balisage |
| `prov.py` | `verify-claims` : arêtes PROV-DM, cycles, racines d'écho, chronologie, locuteurs, hygiène des URL et du CSV |
| `compare.py` | comparaison octet par octet et passage par passage, rapport de dérive, statut de conservation |
| `textnorm.py` | normalisation, nombres et dates, verbes d'attribution, profils de négation EN/FR/RU |
| `chats.py` | lecture des exports et masquage |
| `crossexam.py` | extraction et classement des assertions |
| `mcp_server.py` | serveur JSON-RPC 2.0 sur stdio, deux modes de tramage |
| `synthetic.py` | générateurs de fichiers XLSX, DOCX, PDF, ZIP et d'exports de conversations synthétiques, utilisés par les tests et le banc d'essai |

## Chaîne de recherche

```
requête -> ftsquery (expression sûre) -> FTS5 ou repli littéral -> passages candidats
        -> pour chaque résultat : SHA-256 en flux du fichier source == sha256 du catalogue ?
             non -> IntegrityError, code de sortie 3, aucun résultat restitué
             oui -> résultat avec localisateur et préfixe d'empreinte
        -> pied de page de couverture calculé à partir du catalogue et de l'état de l'index
```

Le nouveau hachage est effectué pour chaque résultat, y compris lorsque plusieurs résultats proviennent du même fichier ; un fichier remplacé entre deux résultats est donc détecté. Le coût croît avec le nombre et la taille des fichiers concernés ; le plafond de 64 Mio borne chaque calcul d'empreinte.

## Ce que l'outil ne fait pas

- Il n'établit pas l'authenticité d'un document, seulement son absence de modification depuis le catalogage.
- Il ne lit pas les images (pas de reconnaissance optique de caractères) et ne se prononce pas sur le sens. Les signalements de dérive et de négation appellent un examen humain.
- Il n'accorde ni ne présume aucun droit. `fulltext_allowed` consigne la décision de l'utilisateur ; l'outil la fait respecter.
- La correspondance par mots-clés du contre-interrogatoire peut manquer des paraphrases et regrouper des énoncés sans rapport qui partagent un vocabulaire. Toute classe autre que `VERIFIED_PRIMARY` appelle une décision humaine.

## Banc d'essai : sept pièges synthétiques

`benchmarks/eval_vault.py` construit tous les jeux d'essai dans un répertoire temporaire et soumet chaque piège au coffre-fort ainsi qu'à une méthode de référence naïve implémentée dans le même script : segments de 400 caractères, recherche de sous-chaînes sans distinction de casse, citation acceptée si ses mots figurent n'importe où dans le fichier, documents jugés « cohérents » à partir d'une similarité difflib de 0,85, médias et modèles comptés comme autant de corroborations, absence de résultat assimilée à une absence dans le corpus, indicateurs d'accès ignorés. Cette méthode de référence ne représente aucun produit particulier.

Tableau tel que produit par `python3 benchmarks/eval_vault.py --format markdown` pour cette version (sortie de l'outil, en anglais) :

| Trap | local-evidence-vault | Naive baseline | Vault caught | Naive caught |
|---|---|---|---|---|
| 1. Post-index tampering (same-size edit) | search refused: SHA-256 mismatch on the hit's source (exit code 3) | returned stale chunk ('150000000'), no hash check (1 hit) | yes | no |
| 2. Moved citation between identical verbs (+ markup/whitespace control) | moved quote FAIL ['QUOTE_CONTEXT_MISMATCH']; control PASS | moved quote accepted; control rejected (false alarm) | yes | no |
| 3. Three-outlet echo of one press release + circular citation loop | echo: ECHO_SINGLE_ROOT (root PressRelease); loop: ['PROV_CYCLE'] | echo: 3 outlets counted as 3 corroborations; loop: each outlet cites another, accepted | yes | no |
| 4. EN/FR/RU negation flips + numeric drift v1 -> v2 | negation flips ['en', 'fr', 'ru']; numbers ['3.5%', '35%']; 4/4 changes found | similarity 0.95 >= 0.85: 'consistent'; 0/4 changes flagged | yes | no |
| 5. False absence: fulltext_allowed false + unextracted scan | 0 hits; footer: indexed 1/3, metadata_only ['contract'], omitted ['minutes']; restricted body withheld | 1 hit(s) quoting the restricted clause (access flag ignored); scan silently skipped (0 chunks), no coverage statement | yes | no |
| 6. xlsx sheet 2 ("Allocations") + docx footnote/hyperlink locators | sheet 2 ("Allocations") row 2; footnote 1 -> https://example.org/order-12 | budget.xlsx chunk 0; report.docx chunk 0; hyperlink target not kept | yes | no |
| 7. Claude + ChatGPT convergent invented figure | NUMERIC_OR_NEGATION_DRIFT (models ['chatgpt', 'claude']; primary sheet 2 ("Allocations") row 2) | 2 of 2 models agree on 175000000: accepted | yes | no |

Caught: vault 7/7, naive baseline 0/7 (Python 3.13.18; seven constructed synthetic traps; not a general accuracy or performance claim).

Ces résultats portent sur sept cas construits, pour lesquels le coffre-fort a été conçu. Ils montrent que les garanties décrites ci-dessus sont tenues dans ces cas. Ils ne mesurent ni l'exactitude, ni le rappel, ni la vitesse sur des collections réelles.
