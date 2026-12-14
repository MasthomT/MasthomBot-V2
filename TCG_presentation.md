# Fel-X TCG — présentation complète du projet

Document de présentation à destination d'un conseiller externe. Il décrit tout ce qui existe aujourd'hui (14/12/2026), les règles fixées et les idées volontairement écartées, pour qu'on puisse proposer de **nouvelles** choses sans repartir sur ce qui a déjà été tranché.

---

## 1. Le contexte

- **La chaîne** : Masthom, streamer Twitch francophone. Ambiance chill / gaming (souvent de l'horreur) et beaucoup d'autodérision. La communauté s'appelle « les Félixiens ». Félix est la mascotte de la chaîne, un chat noir aux yeux vert clair.
- **Le TCG « Fel-X »** est un jeu de cartes à collectionner **100 % gratuit**, construit autour de la chaîne : ses viewers, ses clips, ses jeux, ses emotes, ses moments cultes.
- **Où on joue** :
  - **Sur le live Twitch** : commandes dans le t'chat, récompenses de points de chaîne, animations dans l'overlay OBS.
  - **Sur le site fel-x.icu** : collection, ouverture des boosters, classement, échanges, calendrier de l'Avent. Le viewer se connecte avec son compte Twitch.
- **Le bot maison** (Python / FastAPI / PostgreSQL) gère tout. Une interface d'admin permet au streamer de tout régler.
- **Lancement** : début décembre 2026, donc tout récent.

## 2. Les chiffres (au 14/12/2026)

| | |
|---|---|
| Cartes au catalogue (publiées) | **1 290** |
| Collectionneurs (au moins 1 carte) | **41** |
| Exemplaires distribués | 4 842 |
| Boosters distribués | 2 073 (971 ouverts) |
| Boosters reçus la semaine dernière | ~900, par 39 viewers (le noyau ouvre presque tout) |
| Followers qui n'ont jamais ouvert leur booster de bienvenue | **~1 050** (un Premium offert à tous les followers) |
| Échanges sur les 30 derniers jours | 3 |
| Fusions sur les 30 derniers jours | 3 |
| Vitrines remplies | 15 |
| Joueur le plus avancé | ~44 % des cartes différentes ; les suivants entre 17 et 22 % |

**À retenir** : un petit noyau très actif d'environ 40 personnes, une énorme réserve de followers qui ne sont jamais entrés dans le jeu, et des fonctions sociales (échanges, fusions) encore peu utilisées.

## 3. Les cartes

### 3.1 Les raretés

| Rareté | Cartes au catalogue | Tirage d'une carte normale | Exemplaires numérotés |
|---|---|---|---|
| Base | 424 | 56,4 % | jusqu'à 1 000 |
| Commune | 343 | 27,8 % | 500 |
| Rare | 99 | 10 % | 100 |
| Épique | 201 | 5 % | 50 |
| Légendaire | 141 | 0,5 % | 10 |
| Mythique | 69 | 0,2 % | 5 |
| 1 of 1 | 12 (+1 exclusive de l'Avent) | uniquement dans un God Pack | 1 seul exemplaire au monde |

- **Exemplaires numérotés** : chaque exemplaire porte un numéro de série (« n° 3 / 50 »). Quand tous les exemplaires d'une carte sont sortis, elle ne sort plus.
- **Version brillante (foil)** : n'importe quelle carte peut sortir en brillante, avec environ 1 % de chances. Le taux est multiplié pendant « l'heure brillante ».
- **Full Art** : 167 cartes existent en version Full Art, avec une illustration plein cadre. Il y en a volontairement peu, pour garder la surprise.
- **Carte exclusive de l'Avent** : une carte spéciale réservée au calendrier.
- **Ce qui est sur la carte** : titre, sous-titre, image, une ou deux infos (par exemple « Follow 2 ans · Sub 3 mois »), un texte d'ambiance, une signature, et une attaque et une défense. L'attaque et la défense sont purement décoratives : il n'y a pas de combat.
- **La rareté des cartes Viewer est calculée** à partir de l'ancienneté du follow, des mois de sub et de la présence. Le rôle compte aussi (VIP, modo, artiste). Une carte Viewer ne dépasse pas Épique. Le streamer peut verrouiller ou changer une rareté à la main.
- **Quotas** : la proportion de Mythiques, Légendaires et Épiques dans le catalogue est encadrée (environ 4,5 %, 8,5 % et 13 %).

### 3.2 Les familles de cartes (et donc les séries à compléter)

| Série | Cartes | Ce que c'est |
|---|---|---|
| Clips | 570 | Les clips de la chaîne (titre, auteur, vues). La rareté dépend des vues. |
| Catégories | 268 | Les jeux et catégories streamés. |
| Viewers | 123 | Une carte par viewer actif : uniquement ceux qui suivent la chaîne et ont déjà écrit dans le t'chat. |
| Emotes | 102 | Les emotes de la chaîne. |
| Clippers | 63 | Les viewers qui ont créé des clips (« 34ᵉ clippeur de la chaîne »). |
| Masthou | 47 | Le streamer lui-même, ses moments et ses expressions. |
| Félix | 43 | La mascotte, avec des illustrations originales (Félix en ciré dans un train, Félix en pixel art…). |
| Streamers partenaires | 29 | Les streamers amis ou partenaires. |
| Commandes | 15 | Les commandes cultes du t'chat. |
| Records | 9 | Les records de la chaîne (plus gros raid, plus longue série…). |
| Modérateurs | 6 | Une carte par modo. |
| Citations | 5 | Les phrases cultes. |
| Moments | 5 | Les moments marquants du live. |
| Champions | 4 | Les meilleurs joueurs des mini-jeux de la chaîne. Toujours Mythiques. |
| Full Art | 167 | Les versions illustrées, qui forment aussi une série. |

**Terminer une série** rapporte un booster Premium et des points de score. Il faut au moins 5 cartes dans la série pour qu'elle compte.

### 3.3 Mise à jour automatique

- **Synchronisation automatique** avec Twitch : nouveaux viewers, nouveaux clips, nouveaux jeux, nouvelles emotes. Les nouvelles cartes arrivent en **brouillon**, et le streamer les publie depuis l'admin.
- **Les nouvelles cartes Viewer sortent directement** (première fois qu'un follower écrit dans le t'chat).
- **Une carte supprimée à la main est bloquée** : la synchronisation ne la recrée jamais.
- **Exception pour les viewers inactifs** : leur carte supprimée revient automatiquement, **en brouillon**, s'ils réécrivent un jour dans le t'chat.

## 4. Les boosters

### 4.1 Les types de booster

Chaque booster contient 5 cartes. Ce qui distingue les types, ce sont les raretés minimales garanties :

| Booster | Garantie |
|---|---|
| Booster | aucune |
| Booster XL | 1 Rare minimum |
| Booster Premium | 1 Épique minimum |
| Booster Deluxe | 1 Épique + 1 Rare minimum |
| Booster Ultimate | 1 Légendaire minimum |
| **God Pack** | 5 Mythiques. C'est le **seul** booster où une 1 of 1 peut sortir. |

**Les God Packs** :
- **Par hasard** : 0,3 % de chances, uniquement pour les boosters offerts en remerciement d'un sub, de subs offerts ou de bits. Ce taux n'est jamais affiché publiquement.
- **Offert par le streamer**, de deux façons :
  - **visible**, le viewer sait qu'il en a un ;
  - **caché**, il se glisse dans le prochain booster du viewer, quel que soit son type : surprise totale à l'ouverture.
- **Avec une 1 of 1 garantie** : le streamer peut en mettre une précise, ou une au hasard.
- **Annonce à l'écran** : une grosse animation à l'ouverture.

### 4.2 Comment on obtient des boosters (tout est gratuit ou offert en remerciement)

| Source | Ce qu'on reçoit |
|---|---|
| **Booster gratuit du jour** sur le site | 1 par jour, disponible à 10 h. **Combo** : 4 jours de suite → XL, 7 → Premium, 10 → Deluxe. Sur le site, une simple flamme 🔥 indique que la série est en cours. |
| **Récompense « Booster du jour »** (2 points de chaîne) | 1 par live. **Combo** de lives consécutifs : 7 → XL, 15 → Premium, 21 → Deluxe, 30 → Ultimate. Un live relancé moins de 1 h 30 après le précédent compte comme le même live. |
| **Récompenses de points plus chères** | XL (5 000), Premium (10 000), Deluxe (25 000), avec des limites par live. |
| **Sub / resub** | Tier 1 → XL, Tier 2 → Premium, Tier 3 → Deluxe. |
| **Subs offerts** | Par paliers : 1 → XL, 5 → 5 Premium, 20 → 15 Deluxe, 50 → 40 Deluxe, 100 → 50 Ultimate (un Tier 2 compte pour 2, un Tier 3 pour 5). |
| **Bits** | 100 → Booster, 300 → XL, 500 → Premium, 2 500 → 2 Deluxe, 5 000 → 5 Deluxe, 10 000 → 5 Ultimate. |
| **Podium du live** (First / Deuz / Troiz) | 1ᵉʳ Deluxe, 2ᵉ Premium, 3ᵉ XL. |
| **Trophées de la chaîne** | Selon le niveau : Standard / Bronze → Booster, Argent → XL, Or → Premium, Platine → Deluxe, Diamant → Ultimate. |
| **Série complétée** | 1 Premium. |
| **Calendrier de l'Avent** | Une case par jour du 1ᵉʳ au 24 décembre (détails plus bas). |
| **Cadeau du streamer** | À un viewer précis, depuis l'admin. |
| **Cadeau à tous** | À tous les viewers présents, ou à tous les followers (le Premium de bienvenue). |
| **Giveaway** | `!participer` dans le t'chat, puis tirage au sort. |
| **Raids reçus** | Le streamer qui raide la chaîne reçoit **une carte par viewer amené** (12 viewers = 2 boosters + 2 cartes). Les viewers arrivés avec le raid peuvent gagner 3 cartes chacun pendant 5 minutes. |
| **Boutique d'éclats** | Les éclats gagnés en recyclant ses doubles s'échangent contre des boosters (250 → Booster … 2 400 → Ultimate). |

**Règle légale importante** : les boosters ne sont **jamais vendus**. On ne dit jamais qu'ils sont « achetables ». Ils sont **offerts en remerciement** du soutien (sub, bits), et le site parle de « soutenir la chaîne ».

### 4.3 L'ouverture

- **Sur le site**, avec une animation : le sachet s'ouvre, puis les cartes se retournent une par une. Une lumière apparaît à l'ouverture, et les cartes rares tremblent avant d'être révélées.
- **En live**, avec `!ouvrir` (ou `!ouvrir 12` pour en ouvrir 12 d'un coup) : l'ouverture s'affiche à l'écran du stream.
- **Le bot annonce les belles cartes** dans le t'chat.

## 5. Les fonctions du jeu

### 5.1 Pendant le live (overlay OBS + t'chat)

- **Drop de carte sauvage** : toutes les 60 minutes, une carte apparaît à l'écran pendant 60 secondes. Le premier qui tape `!droptcg` la gagne.
- **Heure brillante** : un créneau de 15 minutes où les cartes brillantes sortent plus souvent. Une grosse annonce s'affiche à l'écran, puis un compte à rebours.
- **Montrer une carte** : un viewer peut afficher une de ses cartes à l'écran du stream.
- **Ouvertures en direct** avec `!ouvrir`.
- **Annonce plein écran** des God Packs.
- **Bandeau discret à 10 h** : « booster gratuit du jour disponible », avec la case de l'Avent du jour en décembre.
- **Giveaways** avec `!participer`.
- **Commandes** : `!cartes` / `!collection` (résumé de sa collection), `!classement` (son rang).

### 5.2 Sur le site fel-x.icu

- **Ma collection** : tri, filtres, cartes en grand avec effet 3D et brillance, doubles empilés.
- **Le classeur** : une page par série. Les emplacements manquants sont grisés, **sans révéler quelles cartes manquent**.
- **Boosters** : ceux à ouvrir, le booster gratuit du jour, et le bouton « Obtenir des boosters en soutenant la chaîne ».
- **Classement** des collectionneurs. Le score dépend de la rareté de chaque carte différente (Base 1 … 1 of 1 250), +10 par brillante, +200 par série complète. Il affiche aussi les cartes, les Mythiques, les séries, les boosters reçus, les God Packs et les 1 of 1.
- **Vitrine** : chaque joueur choisit jusqu'à 3 cartes visibles par tous. **Le reste de la collection est privé.**
- **Échanges** entre viewers : proposition, réponse, puis validation.
- **Recyclage** : un double peut être recyclé en éclats (Base 5 … Mythique 500). Les 1 of 1 ne sont jamais recyclables.
- **Fusion** : 5 doubles se fusionnent en une carte de rareté supérieure.
- **Calendrier de l'Avent**, détaillé plus bas.

### 5.3 Le calendrier de l'Avent (1ᵉʳ au 24 décembre)

- **Une case par jour**, à ouvrir sur le site. Une case manquée est perdue.
- **Contenu** : boosters, éclats, cartes, et une carte **exclusive** qu'on ne trouve que là.
- **Des cases pièges, pour rire** : un « doigt d'honneur », et même un 2ᵉ (« Et bien oui, j'ai deux mains, tu croyais quoi ? »), ainsi qu'un morceau de **charbon**. Le doigt d'honneur est annoncé dans le t'chat.
- **Récompense bonus** si le calendrier est complet.
- **L'image du calendrier** se dévoile case après case.

### 5.4 Les trophées

- **Trophées propres au TCG** : nombre de cartes différentes, d'exemplaires, de boosters ouverts, de drops gagnés, d'Épiques, de Légendaires, de 1 of 1, de séries complètes, de jours d'Avent…
- **Ils sont reliés au système de trophées de la chaîne**, et chaque trophée rapporte un booster.
- **Règle** : les trophées suivent toujours les raretés actuelles des cartes. Si une carte monte de rareté, ceux qui l'ont méritent le trophée correspondant. Si une carte baisse, les trophées obtenus uniquement grâce à elle sont retirés.

### 5.5 L'admin du streamer

Tout se règle sans toucher au code :
- **Gestion du catalogue** : éditeur de cartes, publication des brouillons, liste des cartes supprimées.
- **Réglages des boosters** : récompenses de points, paliers des subs, des bits et des combos, booster du jour, God Packs, chances de brillance, heure brillante, drops, recyclage et boutique, fusion, quotas.
- **Cadeaux** : don de boosters, God Packs avec ou sans 1 of 1, cadeau à tous, giveaways.
- **Suivi** : classement complet avec la collection de chacun, échanges en cours, historique des boosters.
- **Tests** : déclenchement des animations du stream sur demande.

## 6. Règles fixes et principes

- **Gratuit, toujours.** Rien ne se vend. Les boosters sont des **remerciements**. On ne dit jamais qu'un booster s'achète.
- **On n'affiche jamais publiquement les chances** des God Packs.
- **On ne montre jamais le catalogue complet** aux viewers : la découverte fait partie du plaisir. Le classeur montre des emplacements vides, sans dire ce qui manque.
- **Collection privée**, sauf les 3 cartes de la vitrine.
- **Un viewer qui n'a jamais écrit dans le t'chat n'a pas de carte.**
- **Le streamer ne joue pas** : son compte ne garde pas de cartes, celles qu'il avait ont été retirées.
- **Sur les cartes Viewer**, pas d'info du genre « vu la dernière fois le ». On met plutôt une phrase sympa liée au profil (VIP, modo, artiste, sub, ancienneté…).
- **Le ton** : humour et autodérision sans limite sur le streamer (Masthom = verlan de Thomas, le karma, « I'm Just Sleeping »…).
- **Pas de seuil de « trop de cartes »** : le catalogue est volontairement grand, pour durer des mois.

## 7. Ce qui a été essayé, envisagé, puis écarté (à ne pas reproposer)

| Idée | Décision | Pourquoi |
|---|---|---|
| **Saisons** (nouvelle vague de cartes, badge « saison 1 », classement de fin de saison) | Abandonnée le 07/12 | Trop pénible à gérer. Avec plus de 1 200 cartes, il faudra déjà longtemps pour tout avoir. |
| **Cartes « Raid »** (une carte par raid reçu, 114 prêtes en brouillon) | Retirées le 07/12 ; seules les cartes **Record** sont restées | Trop nombreuses et peu intéressantes. Les records (plus gros raid…) suffisent. |
| **Cartes des viewers jamais vus ou inactifs** | 32 cartes supprimées le 14/12 | Des cartes de gens que personne ne connaît. Ceux qui les avaient ont reçu une carte de même rareté (brillante si l'originale l'était). La carte revient en brouillon si le viewer redevient actif. |
| **Carte d'un « champion » qui n'existait pas** | Supprimée | Erreur de données. Les cartes Champion sont passées en Mythique et dans les boosters. |
| **Info « vu la dernière fois le » sur les cartes Viewer** | Retirée | Pas sympa, et souvent fausse. |
| **Heures de visionnage et nombre de messages sur les cartes Viewer** | Remplacés | Souvent à 0, donc peu flatteur. |
| **Cartes gardées par le compte du streamer** (dont une 1 of 1) | Toutes retirées | Le streamer ne doit pas concurrencer ses viewers. |
| **God Pack par hasard dans les boosters gratuits** | Refusé dès le départ | Le hasard du God Pack est réservé aux remerciements (sub, bits). Les God Packs des boosters donnés sont toujours un choix du streamer. |
| **Afficher le combo en détail sur le site** (« encore 2 jours pour un XL… ») | Refusé le 14/12 | Le streamer préfère la surprise : juste une flamme 🔥 quand la série continue, rien quand elle est cassée. |
| **Un God Pack obtenu par erreur** | Retiré le 12/12 (5 cartes) | Correction manuelle. |
| **Plusieurs animations du stream séparées par source** | Écartées | Elles saturaient OBS. Tout passe par une seule source d'événements. |

## 8. Points faibles identifiés (pistes de réflexion)

1. **~1 050 followers n'ont jamais ouvert leur booster de bienvenue.** Le jeu ne touche qu'une quarantaine de personnes.
2. **Les fonctions sociales sont peu utilisées** : 3 échanges et 3 fusions en un mois.
3. **La pyramide des raretés est bancale** : il y a moins de Rares (99) que d'Épiques (201) et de Légendaires (141). Les Rares deviennent vite des doublons, et ce sont les Épiques et Légendaires qui bloquent la progression.
4. **La fin de collection est lente** : passé 60 à 70 %, on tire surtout des doublons.
5. **Pas d'objectif court terme renouvelé** : pas de défis hebdomadaires ni de quêtes.

## 9. Contraintes pour toute nouvelle idée

- **Pas d'argent**, pas de vente, pas de mécanique qui ressemble à un achat de boosters.
- **Pas de saisons.**
- **Rien qui révèle le catalogue** ou les cartes manquantes.
- **Pas d'affichage public des chances des God Packs.**
- **Overlay OBS** : discret, et une seule source d'événements (OBS sature vite).
- **Petit public** : environ 40 joueurs actifs, une communauté très soudée. Les idées doivent marcher à cette échelle (pas besoin de matchmaking, d'enchères à grande échelle, etc.).
- **Tout doit rester réglable depuis l'admin** par le streamer.
