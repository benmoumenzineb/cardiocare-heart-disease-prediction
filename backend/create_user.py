"""Create the first doctor account (or another account) from a trusted local terminal."""
from getpass import getpass

from backend.database import connect, initialize_database
from backend.security import hash_password


def main() -> None:
    initialize_database()
    with connect() as db:
        has_doctor = db.execute("SELECT 1 FROM users WHERE role='doctor' AND active=1 LIMIT 1").fetchone() is not None
    print("Création d’un compte de l’équipe médicale")
    username = input("Nom de connexion : ").strip()
    display_name = input("Nom affiché : ").strip()
    if len(username) < 3:
        raise SystemExit("Le nom de connexion doit contenir au moins 3 caractères.")
    if len(display_name) < 2:
        raise SystemExit("Le nom affiché doit contenir au moins 2 caractères.")
    if has_doctor:
        role = input("Rôle (doctor/nurse) [nurse] : ").strip().lower() or "nurse"
    else:
        print("Aucun médecin actif : le premier compte doit être un médecin.")
        role = "doctor"
    if role not in {"doctor", "nurse"}:
        raise SystemExit("Rôle invalide. Choisissez doctor ou nurse.")
    password = getpass("Mot de passe (12 caractères minimum) : ")
    confirmation = getpass("Confirmez le mot de passe : ")
    if len(password) < 12:
        raise SystemExit("Le mot de passe doit contenir au moins 12 caractères.")
    if password != confirmation:
        raise SystemExit("Les mots de passe ne correspondent pas.")
    with connect() as db:
        try:
            db.execute("INSERT INTO users(username, display_name, role, password_hash) VALUES (?, ?, ?, ?)", (username, display_name, role, hash_password(password)))
        except Exception as exc:
            if "UNIQUE constraint failed" in str(exc):
                raise SystemExit("Ce nom de connexion est déjà utilisé.") from exc
            raise
    print(f"Compte {role} créé.")


if __name__ == "__main__":
    main()
