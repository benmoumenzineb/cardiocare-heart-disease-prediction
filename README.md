# CardioCare

Prototype React et FastAPI pour l’équipe médicale. Il utilise le pipeline complet `pipeline_heart.joblib`; le prétraitement reste dans le pipeline. Une prédiction est une aide à la décision, pas un diagnostic.

## Installation et premier compte

Installer les dépendances une fois :

```powershell
python -m pip install -r backend/requirements.txt
npm install
```

Créer le premier compte médecin dans un terminal local. Le mot de passe est saisi sans être affiché :

```powershell
python -m backend.create_user
```

Puis lancer l’application :

```powershell
npm run dev
```

Ouvrir **http://localhost:5174**. Le lanceur vérifie le modèle et la base, démarre l’API sur un port disponible entre 8000 et 8010, puis configure le proxy Vite. Le port 8000 peut déjà être utilisé par un ancien serveur ; celui-ci sera laissé intact et l’API SQLite utilisera alors un autre port libre. Arrêter les services avec `Ctrl+C` dans le terminal de lancement.

Pour garder la même clé de session après un redémarrage de l’API, définir `APP_SECRET_KEY` avant `npm run dev`. Si elle n’est pas définie, une clé de développement temporaire est créée à chaque démarrage et les utilisateurs devront se reconnecter.

## Rôles et données

- Un médecin peut créer et désactiver les comptes, créer/modifier/archiver les dossiers patients et confirmer un diagnostic.
- Les médecins et infirmiers peuvent consulter les patients et leur historique, lancer des évaluations et enregistrer un retour.
- L’archivage d’un patient le retire des dossiers actifs, mais conserve son historique et sa traçabilité.
- Les mots de passe sont hachés avec PBKDF2-HMAC-SHA256. Les sessions sont signées, expirent après huit heures et sont révocables à la déconnexion.
- SQLite est stocké dans `backend/cardiocare.sqlite3` (ignoré par Git). Les données ne sont pas chiffrées au repos : protéger l’accès au compte Windows et sauvegarder le fichier de base de manière contrôlée.
- Uvicorn est démarré sans journal d’accès HTTP ; les données cliniques ne sont pas écrites dans les journaux applicatifs.

## Historique et suivi

Chaque évaluation stocke les 11 variables brutes, la prédiction, sa probabilité, son temps de calcul, l’utilisateur et la date. Un médecin peut ensuite saisir le diagnostic clinique confirmé. Les cas confirmés sont accessibles à un médecin via `GET /api/evaluations/confirmed` pour une évaluation ultérieure ; le modèle ne se réentraîne pas automatiquement. Les retours des testeurs sont rattachés aux évaluations et agrégés dans le tableau de bord.

Les statistiques d’activité, de temps moyen, de dossiers actifs, de confirmations et de retours viennent de SQLite. Elles décrivent l’usage enregistré, pas les performances cliniques du modèle.

## API et modèle

- `POST /api/auth/login`, `POST /api/auth/logout`, `GET /api/auth/me`
- `GET/POST /api/users`, `DELETE /api/users/{id}` (médecin)
- `GET/POST /api/patients`, `POST /api/patients/search`, `PUT/DELETE /api/patients/{id}`
- `POST /api/predict` (session requise, `X-Patient-ID` requis), `GET /api/patients/{id}/evaluations`
- `POST /api/evaluations/{id}/feedback`, `POST /api/evaluations/{id}/confirmation`
- `GET /api/dashboard`, `GET /api/evaluations/recent`, `GET /api/evaluations/confirmed`

La requête de prédiction conserve exactement les 11 colonnes attendues par le modèle. Le seuil est `THRESHOLD = 0.5`, comme le seuil par défaut du classifieur. `scikit-learn==1.6.1` est nécessaire pour charger le fichier joblib.
