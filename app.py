
import streamlit as st
import sqlite3  # utilisé uniquement pour récupérer une ancienne base SQLite si elle existe
import os
import psycopg
from psycopg.rows import dict_row
import hashlib
import secrets
import json
import html
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

# =========================================================
# AC EQUITATION - APPLICATION DU CLUB
# =========================================================

st.set_page_config(
    page_title="AC Équitation",
    page_icon="🐴",
    layout="wide"
)

# Ancienne base locale : utilisée uniquement pour tenter une migration automatique.
LEGACY_DB = "ac_equitation.db"


# -------------------- DESIGN AC EQUITATION --------------------

st.markdown("""
<style>
.stApp {
    background: #F3F7FC;
    color: #20364D;
}

/* Titres */
h1, h2, h3 {
    color: #174F83 !important;
    font-weight: 750;
}

/* Barre latérale */
section[data-testid="stSidebar"] {
    background: #E5EFFA;
    border-right: 1px solid #D0E0F1;
}

/* Boutons */
.stButton > button,
.stFormSubmitButton > button {
    background: #1768AC;
    color: white;
    border: none;
    border-radius: 12px;
    padding: 10px 18px;
    font-weight: 600;
}

.stButton > button:hover,
.stFormSubmitButton > button:hover {
    background: #104B80;
    color: white;
}

/* Cartes */
div[data-testid="stVerticalBlockBorderWrapper"] {
    background: white;
    border: 1px solid #DCE8F4;
    border-radius: 16px;
    padding: 12px;
}

/* Formulaires */
div[data-testid="stForm"] {
    background: white;
    border: 1px solid #DCE8F4;
    border-radius: 16px;
    padding: 20px;
}

/* Onglets du coach */
.stTabs [data-baseweb="tab-list"] {
    gap: 8px;
    background: #E5EFFA;
    padding: 9px;
    border-radius: 14px;
}

.stTabs [data-baseweb="tab"] {
    background: white;
    color: #174F83;
    border-radius: 10px;
    padding: 12px 16px;
    font-weight: 600;
}

.stTabs [aria-selected="true"] {
    background: #1768AC !important;
    color: white !important;
}

/* Indicateurs */
div[data-testid="stMetric"] {
    background: white;
    border: 1px solid #DCE8F4;
    border-radius: 14px;
    padding: 16px;
}

/* Grandes fenêtres de rubriques coach */
div[data-testid="stDialog"] > div {
    width: 95vw !important;
    max-width: 1500px !important;
}

/* Navigation publique */
div[data-testid="stRadio"] > div {
    gap: 8px;
}

div[data-testid="stRadio"] label {
    background: white;
    border: 1px solid #D4E3F2;
    border-radius: 10px;
    padding: 9px 15px;
    color: #174F83;
    font-weight: 600;
}

/* Séparateurs */
hr {
    border-color: #DCE8F4;
}

</style>
""", unsafe_allow_html=True)

# -------------------- BASE DE DONNEES SUPABASE --------------------

if "DATABASE_URL" not in st.secrets:
    st.error(
        "La connexion Supabase manque. Ajoute DATABASE_URL dans "
        "Settings > Secrets sur Streamlit Community Cloud."
    )
    st.stop()


@st.cache_resource
def get_database_connection(database_url):
    return psycopg.connect(
        database_url,
        sslmode="require",
        connect_timeout=15,
        row_factory=dict_row
    )


db = get_database_connection(st.secrets["DATABASE_URL"])


def execute(sql, values=()):
    try:
        cur = db.execute(sql.replace("?", "%s"), values)
        db.commit()
        return cur
    except Exception:
        db.rollback()
        raise


def rows(sql, values=()):
    try:
        result = db.execute(sql.replace("?", "%s"), values).fetchall()
        db.commit()
        return result
    except Exception:
        db.rollback()
        raise


def one(sql, values=()):
    try:
        result = db.execute(sql.replace("?", "%s"), values).fetchone()
        db.commit()
        return result
    except Exception:
        db.rollback()
        raise


def insert_id(sql, values=()):
    try:
        cur = db.execute(sql.replace("?", "%s"), values)
        result = cur.fetchone()
        db.commit()
        return result["id"]
    except Exception:
        db.rollback()
        raise


BACKUP_TABLES = [
    "families", "weekly_assignments", "coaches", "children",
    "ponies", "lessons", "assignments", "dp_requests", "requests",
    "lesson_changes", "stages", "events", "registrations", "posts",
    "rides", "notifications", "stable_staff", "stable_tasks",
    "full_boarding", "owners", "owner_horses",
    "owner_horse_assignments", "pony_assignments", "daily_assignments",
    "daily_lesson_absences", "equid_weekly_limits", "payments", "polls", "poll_options",
    "poll_votes", "student_accounts"
]


def migrate_legacy_sqlite():
    """
    Tente de transférer l'ancienne base SQLite locale vers Supabase.
    La migration ne se fait que si la base locale contient des données
    et si les tables Supabase sont encore vides.
    """
    if not os.path.exists(LEGACY_DB):
        return

    try:
        legacy = sqlite3.connect(
            f"file:{LEGACY_DB}?mode=ro",
            uri=True
        )
        legacy.row_factory = sqlite3.Row

        db.execute("""
            CREATE TABLE IF NOT EXISTS ac_equitation_migrations (
                name TEXT PRIMARY KEY,
                completed_at TIMESTAMPTZ DEFAULT NOW()
            )
        """)
        already_done = db.execute(
            "SELECT name FROM ac_equitation_migrations "
            "WHERE name='sqlite_to_supabase_v1'"
        ).fetchone()
        if already_done:
            legacy.close()
            return

        legacy_tables = {
            row["name"] for row in legacy.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }

        tables_with_data = []
        for table in BACKUP_TABLES:
            if table in legacy_tables:
                count = legacy.execute(
                    f'SELECT COUNT(*) FROM "{table}"'
                ).fetchone()[0]
                if count:
                    tables_with_data.append(table)

        if not tables_with_data:
            legacy.close()
            return

        # Import non destructif : les lignes déjà présentes dans Supabase
        # ne sont jamais remplacées.
        for table in tables_with_data:
            source_rows = legacy.execute(
                f'SELECT * FROM "{table}"'
            ).fetchall()
            source_columns = [item[1] for item in legacy.execute(
                f'PRAGMA table_info("{table}")'
            ).fetchall()]

            target_columns = {
                row["column_name"] for row in db.execute(
                    """SELECT column_name
                    FROM information_schema.columns
                    WHERE table_schema='public' AND table_name=%s""",
                    (table,)
                ).fetchall()
            }

            columns = [column for column in source_columns if column in target_columns]
            if not columns:
                continue

            column_sql = ", ".join(f'"{column}"' for column in columns)
            placeholders = ", ".join(["%s"] * len(columns))
            insert_sql = (
                f'INSERT INTO "{table}" ({column_sql}) '
                f'VALUES ({placeholders}) ON CONFLICT DO NOTHING'
            )

            for source_row in source_rows:
                values = tuple(source_row[column] for column in columns)
                db.execute(insert_sql, values)

            if "id" in columns:
                sequence = db.execute(
                    "SELECT pg_get_serial_sequence(%s, 'id') AS seq",
                    (table,)
                ).fetchone()["seq"]
                maximum = db.execute(
                    f'SELECT MAX(id) AS maximum FROM "{table}"'
                ).fetchone()["maximum"]
                if sequence and maximum is not None:
                    db.execute(
                        "SELECT setval(%s, %s, true)",
                        (sequence, maximum)
                    )

        db.execute(
            "INSERT INTO ac_equitation_migrations (name) "
            "VALUES ('sqlite_to_supabase_v1') ON CONFLICT DO NOTHING"
        )
        db.commit()
        legacy.close()
        st.sidebar.success(
            "Anciennes données locales transférées vers Supabase."
        )

    except Exception as error:
        db.rollback()
        try:
            legacy.close()
        except Exception:
            pass
        st.error(
            "La tentative de récupération de l'ancienne base a échoué. "
            "Les données Supabase existantes n'ont pas été écrasées. "
            "Vérifie la configuration de Supabase ou contacte-moi avec "
            "une capture de l'erreur (sans aucun secret)."
        )
        st.stop()


def create_backup_json():
    contenu = {
        "format": "AC_EQUITATION_BACKUP_V1",
        "created_at": datetime.now().isoformat(),
        "tables": {}
    }
    for table in BACKUP_TABLES:
        contenu["tables"][table] = [
            dict(record) for record in rows(f'SELECT * FROM "{table}" ORDER BY 1')
        ]
    return json.dumps(
        contenu,
        ensure_ascii=False,
        indent=2,
        default=str
    ).encode("utf-8")


def restore_backup_json(backup_bytes):
    contenu = json.loads(backup_bytes.decode("utf-8"))
    if contenu.get("format") != "AC_EQUITATION_BACKUP_V1":
        raise ValueError("Ce fichier n'est pas une sauvegarde AC Équitation.")
    tables = contenu.get("tables")
    if not isinstance(tables, dict):
        raise ValueError("Le contenu de la sauvegarde est invalide.")

    try:
        for table in BACKUP_TABLES:
            enregistrements = tables.get(table, [])
            if not isinstance(enregistrements, list):
                raise ValueError(f"Les données de la table {table} sont invalides.")

            colonnes_db = {
                row["column_name"] for row in db.execute(
                    """SELECT column_name
                    FROM information_schema.columns
                    WHERE table_schema='public' AND table_name=%s""",
                    (table,)
                ).fetchall()
            }

            for record in enregistrements:
                if not isinstance(record, dict):
                    continue
                colonnes = [
                    col for col in record.keys()
                    if col in colonnes_db
                ]
                if not colonnes:
                    continue

                colonnes_sql = ", ".join(f'"{col}"' for col in colonnes)
                marqueurs = ", ".join(["%s"] * len(colonnes))
                valeurs = tuple(record[col] for col in colonnes)

                db.execute(
                    f'INSERT INTO "{table}" ({colonnes_sql}) '
                    f'VALUES ({marqueurs}) ON CONFLICT DO NOTHING',
                    valeurs
                )

            if "id" in colonnes_db:
                sequence = db.execute(
                    "SELECT pg_get_serial_sequence(%s, 'id') AS seq",
                    (table,)
                ).fetchone()["seq"]
                maximum = db.execute(
                    f'SELECT MAX(id) AS maximum FROM "{table}"'
                ).fetchone()["maximum"]
                if sequence and maximum is not None:
                    db.execute(
                        "SELECT setval(%s, %s, true)",
                        (sequence, maximum)
                    )

        db.commit()
    except Exception:
        db.rollback()
        raise


def init_db():
    tables = [
        """CREATE TABLE IF NOT EXISTS families (
            id BIGSERIAL PRIMARY KEY,
            nom TEXT, email TEXT, telephone TEXT,
            username TEXT UNIQUE, password TEXT
        )""",
        
        """CREATE TABLE IF NOT EXISTS weekly_assignments (
            id BIGSERIAL PRIMARY KEY,
            semaine_debut TEXT,
            child_id INTEGER,
            lesson_id INTEGER,
            pony_id INTEGER,
            UNIQUE(semaine_debut, child_id, lesson_id)
        )""",

        
        """CREATE TABLE IF NOT EXISTS weekly_assignments (
            id BIGSERIAL PRIMARY KEY,
            semaine_debut TEXT,
            child_id INTEGER,
            pony_id INTEGER,
            lesson_id INTEGER,
            UNIQUE(semaine_debut, child_id, lesson_id)
        )""",
        
        """CREATE TABLE IF NOT EXISTS coaches (
            id BIGSERIAL PRIMARY KEY,
            username TEXT UNIQUE,
            password TEXT,
            nom TEXT
        )""",

        """CREATE TABLE IF NOT EXISTS children (
            id BIGSERIAL PRIMARY KEY,
            family_id INTEGER,
            prenom TEXT,
            age INTEGER,
            galop TEXT,
            photo TEXT
        )""",

        """CREATE TABLE IF NOT EXISTS ponies (
            id BIGSERIAL PRIMARY KEY,
            nom TEXT,
            age INTEGER,
            description TEXT,
            photo TEXT,
            actif INTEGER DEFAULT 1
        )""",

        """CREATE TABLE IF NOT EXISTS lessons (
            id BIGSERIAL PRIMARY KEY,
            jour TEXT,
            heure TEXT,
            duree INTEGER,
            niveau TEXT,
            places INTEGER
        )""",

        """CREATE TABLE IF NOT EXISTS assignments (
            id BIGSERIAL PRIMARY KEY,
            child_id INTEGER,
            pony_id INTEGER,
            lesson_id INTEGER
        )""",

        """CREATE TABLE IF NOT EXISTS dp_requests (
            id BIGSERIAL PRIMARY KEY,
            family_id INTEGER,
            child_id INTEGER,
            courses TEXT,
            poney_souhaite TEXT DEFAULT '',
            statut TEXT DEFAULT 'En attente'
        )""",# Ajouter la colonne du poney souhaité si elle n'existe pas
       
    """CREATE TABLE IF NOT EXISTS requests (
            id BIGSERIAL PRIMARY KEY,
            family_id INTEGER,
            child_id INTEGER,
            type TEXT,
            details TEXT,
            created TEXT,
            statut TEXT DEFAULT 'En attente'
        )""",

        """CREATE TABLE IF NOT EXISTS lesson_changes (
            id BIGSERIAL PRIMARY KEY,
            lesson_id INTEGER,
            date_cours TEXT,
            action TEXT,
            nouvelle_date TEXT,
            nouvelle_heure TEXT,
            message TEXT
        )""",

        """CREATE TABLE IF NOT EXISTS stages (
            id BIGSERIAL PRIMARY KEY,
            nom TEXT,
            discipline TEXT,
            date_stage TEXT,
            horaire TEXT,
            niveau TEXT,
            places INTEGER,
            tarif REAL
        )""",

        """CREATE TABLE IF NOT EXISTS events (
            id BIGSERIAL PRIMARY KEY,
            nom TEXT,
            date_event TEXT,
            description TEXT,
            tarif REAL
        )""",

        """CREATE TABLE IF NOT EXISTS registrations (
            id BIGSERIAL PRIMARY KEY,
            family_id INTEGER,
            child_id INTEGER,
            type TEXT,
            item_id INTEGER,
            statut TEXT DEFAULT 'Inscrit'
        )""",

        """CREATE TABLE IF NOT EXISTS posts (
            id BIGSERIAL PRIMARY KEY,
            titre TEXT,
            contenu TEXT,
            photo TEXT,
            date_post TEXT
        )""",

        """CREATE TABLE IF NOT EXISTS rides (
            id BIGSERIAL PRIMARY KEY,
            nom_responsable TEXT,
            telephone TEXT,
            email TEXT,
            prenom_enfant TEXT,
            date_balade TEXT,
            horaire TEXT,
            tarif REAL,
            statut TEXT DEFAULT 'En attente'
        )""",

        """CREATE TABLE IF NOT EXISTS notifications (
            id BIGSERIAL PRIMARY KEY,
            family_id INTEGER,
            message TEXT,
            date_creation TEXT
        )"""
    ]

    for table in tables:
        db.execute(table)
    
    # COMPTES PALEFRENIERS
    db.execute("""
        CREATE TABLE IF NOT EXISTS stable_staff (
            id BIGSERIAL PRIMARY KEY,
            nom TEXT NOT NULL,
            username TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            actif INTEGER DEFAULT 1
        )
    """)

    # TACHES DES PALEFRENIERS
    db.execute("""
        CREATE TABLE IF NOT EXISTS stable_tasks (
            id BIGSERIAL PRIMARY KEY,
            titre TEXT NOT NULL,
            description TEXT,
            staff_id INTEGER,
            date_tache TEXT,
            statut TEXT DEFAULT 'À faire'
        )
    """)

    # PENSIONS COMPLETES SUR LES CHEVAUX DU CLUB
    db.execute("""
        CREATE TABLE IF NOT EXISTS full_boarding (
            id BIGSERIAL PRIMARY KEY,
            pony_id INTEGER NOT NULL,
            child_id INTEGER NOT NULL,
            date_debut TEXT,
            date_fin TEXT,
            tarif REAL DEFAULT 0,
            statut TEXT DEFAULT 'Active'
        )
    """)

    # PROPRIETAIRES EXTERIEURS
    db.execute("""
        CREATE TABLE IF NOT EXISTS owners (
            id BIGSERIAL PRIMARY KEY,
            nom TEXT NOT NULL,
            telephone TEXT,
            email TEXT
        )
    """)

    # CHEVAUX DES PROPRIETAIRES
    db.execute("""
        CREATE TABLE IF NOT EXISTS owner_horses (
            id BIGSERIAL PRIMARY KEY,
            nom TEXT NOT NULL,
            owner_id INTEGER,
            description TEXT,
            disponible INTEGER DEFAULT 1
        )
    """)

    # ATTRIBUTIONS DES CHEVAUX PROPRIETAIRES
    db.execute("""
        CREATE TABLE IF NOT EXISTS owner_horse_assignments (
            id BIGSERIAL PRIMARY KEY,
            horse_id INTEGER,
            child_id INTEGER,
            lesson_id INTEGER,
            semaine TEXT,
            UNIQUE(horse_id, lesson_id, semaine)
        )
    """)

    # VERIFICATION DU NOM DE FAMILLE DES ELEVES
    db.execute(
        "ALTER TABLE children ADD COLUMN IF NOT EXISTS nom TEXT DEFAULT ''"
    )
    db.commit()
    # Attributions hebdomadaires des poneys et chevaux
    db.execute("""
        CREATE TABLE IF NOT EXISTS pony_assignments (
            id BIGSERIAL PRIMARY KEY,
            child_id INTEGER,
            lesson_id INTEGER,
            pony_id INTEGER,
            semaine TEXT,
            UNIQUE(child_id, lesson_id, semaine)
        )
    """)
    db.commit()   
    # Colonnes ajoutées lors des évolutions de l'application
    db.execute(
        "ALTER TABLE dp_requests ADD COLUMN IF NOT EXISTS "
        "poney_souhaite TEXT DEFAULT ''"
    )
    db.execute(
        "ALTER TABLE assignments ADD COLUMN IF NOT EXISTS date_cours TEXT"
    )

    # Attributions ponctuelles pour une date précise (sans écraser le planning habituel)
    db.execute("""
        CREATE TABLE IF NOT EXISTS daily_assignments (
            id BIGSERIAL PRIMARY KEY,
            date_cours TEXT NOT NULL,
            lesson_id INTEGER NOT NULL,
            child_id INTEGER NOT NULL,
            pony_id INTEGER,
            UNIQUE(date_cours, lesson_id, child_id)
        )
    """)
    # Absences ponctuelles d'un cavalier pour un cours et une date précise.
    # Cette table séparée conserve l'inscription habituelle du cavalier.
    db.execute("""
        CREATE TABLE IF NOT EXISTS daily_lesson_absences (
            id BIGSERIAL PRIMARY KEY,
            date_cours TEXT NOT NULL,
            lesson_id INTEGER NOT NULL,
            child_id INTEGER NOT NULL,
            created_at TEXT DEFAULT '',
            UNIQUE(date_cours, lesson_id, child_id)
        )
    """)
    # Limite hebdomadaire personnalisable par équidé (600 min = 10 h par défaut)
    db.execute("""
        CREATE TABLE IF NOT EXISTS equid_weekly_limits (
            pony_id INTEGER PRIMARY KEY,
            max_minutes INTEGER NOT NULL DEFAULT 600
        )
    """)
    # Suivi des règlements de cours et de stages
    db.execute("""
        CREATE TABLE IF NOT EXISTS payments (
            id BIGSERIAL PRIMARY KEY, child_id INTEGER NOT NULL,
            type TEXT NOT NULL, item_id INTEGER, label TEXT NOT NULL,
            amount REAL DEFAULT 0, statut TEXT DEFAULT 'À payer',
            date_echeance TEXT, created_at TEXT
        )
    """)
    # Sondages et réponses nominatives liées au cavalier connecté
    db.execute("""
        CREATE TABLE IF NOT EXISTS polls (
            id BIGSERIAL PRIMARY KEY, question TEXT NOT NULL,
            active INTEGER DEFAULT 1, created_at TEXT
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS poll_options (
            id BIGSERIAL PRIMARY KEY, poll_id INTEGER NOT NULL,
            option_text TEXT NOT NULL
        )
    """)
    db.execute("""
        CREATE TABLE IF NOT EXISTS poll_votes (
            id BIGSERIAL PRIMARY KEY, poll_id INTEGER NOT NULL,
            option_id INTEGER NOT NULL, child_id INTEGER NOT NULL,
            created_at TEXT, UNIQUE(poll_id, child_id)
        )
    """)
    # Accès élève : code individuel créé par le coach, en complément du nom et du cours habituel
    db.execute("""
        CREATE TABLE IF NOT EXISTS student_accounts (
            child_id INTEGER PRIMARY KEY, pin_hash TEXT NOT NULL
        )
    """)
    db.execute("ALTER TABLE requests ADD COLUMN IF NOT EXISTS rattrapage_date TEXT")
    db.execute("ALTER TABLE requests ADD COLUMN IF NOT EXISTS rattrapage_lesson_id INTEGER")
    db.execute("ALTER TABLE requests ADD COLUMN IF NOT EXISTS absence_date TEXT")
    db.execute("ALTER TABLE registrations ADD COLUMN IF NOT EXISTS paiement_statut TEXT DEFAULT 'À payer'")

    db.execute("""
        CREATE TABLE IF NOT EXISTS ac_equitation_migrations (
            name TEXT PRIMARY KEY,
            completed_at TIMESTAMPTZ DEFAULT NOW()
        )
    """)
    db.commit()

init_db()
# Bibliothèque des cours personnels des coachs (PostgreSQL / Supabase).
db.execute("""CREATE TABLE IF NOT EXISTS coach_personal_courses (
    id BIGSERIAL PRIMARY KEY,
    coach_id BIGINT NOT NULL,
    title TEXT NOT NULL,
    discipline TEXT DEFAULT '',
    galop TEXT DEFAULT '',
    niveau TEXT DEFAULT '',
    nb_cavaliers INTEGER DEFAULT 1,
    duree INTEGER DEFAULT 45,
    contenu TEXT NOT NULL,
    created_at TIMESTAMPTZ DEFAULT NOW()
)""")
db.commit()
migrate_legacy_sqlite()

def equid_weekly_minutes(pony_id, exclude_assignment_id=None):
    sql = """SELECT COALESCE(SUM(COALESCE(l.duree, 0)), 0) AS minutes
             FROM assignments a JOIN lessons l ON l.id=a.lesson_id
             WHERE a.pony_id=?"""
    values = [pony_id]
    if exclude_assignment_id is not None:
        sql += " AND a.id<>?"
        values.append(exclude_assignment_id)
    result = one(sql, tuple(values))
    return int(result["minutes"] or 0) if result else 0

def equid_weekly_limit(pony_id):
    result = one("SELECT max_minutes FROM equid_weekly_limits WHERE pony_id=?", (pony_id,))
    return int(result["max_minutes"]) if result else 600


# -------------------- SECURITE --------------------

def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode(),
        salt.encode(),
        200000
    ).hex()
    return salt + "$" + digest


def check_password(password, stored):
    try:
        salt, digest = stored.split("$", 1)
        return secrets.compare_digest(
            hash_password(password, salt),
            stored
        )
    except Exception:
        return False


def coach_setup_code():
    try:
        return st.secrets["COACH_SETUP_CODE"]
    except Exception:
        return ""


def notify_family(family_id, message):
    execute(
        """INSERT INTO notifications
        (family_id, message, date_creation)
        VALUES (?, ?, ?)""",
        (family_id, message, datetime.now().strftime("%d/%m/%Y %H:%M"))
    )


def notify_all_families(message):
    for family in rows("SELECT id FROM families"):
        notify_family(family["id"], message)


# -------------------- SESSION --------------------

if "role" not in st.session_state:
    st.session_state.role = None

if "user_id" not in st.session_state:
    st.session_state.user_id = None

if "username" not in st.session_state:
    st.session_state.username = None


def logout():
    st.session_state.role = None
    st.session_state.user_id = None
    st.session_state.username = None
    st.rerun()


# -------------------- TITRE --------------------

st.title("🐴 AC ÉQUITATION")
st.caption("Le club, les cavaliers et les poneys réunis au même endroit.")

if st.session_state.role:
    st.sidebar.success(
        "Connecté : " + str(st.session_state.username)
    )
    if st.sidebar.button("Déconnexion"):
        logout()


# =========================================================
# ESPACE PUBLIC
# =========================================================

def public_page():

    menu = st.radio(
        "Navigation",
        [
            "Accueil",
            "Nos poneys",
            "Planning",
            "Stages",
            "Concours et événements",
            "Actualités",
            "Balades",
            "Connexion",
            "Créer un compte"
        ],
        horizontal=True
    )

    st.divider()

    # ---------------- ACCUEIL ----------------

    if menu == "Accueil":
        st.header("Bienvenue à AC Équitation")
        st.write(
            "Bienvenue sur l'espace en ligne du club. "
            "Retrouvez les informations, les poneys, "
            "les activités et les actualités."
        )

        a, b, c = st.columns(3)
        a.metric("Poneys", len(rows(
            "SELECT id FROM ponies WHERE actif=1"
        )))
        b.metric("Stages", len(rows("SELECT id FROM stages")))
        c.metric("Événements", len(rows("SELECT id FROM events")))

        st.subheader("Les dernières actualités")
        for post in rows(
            "SELECT * FROM posts ORDER BY id DESC LIMIT 5"
        ):
            with st.container(border=True):
                st.subheader(post["titre"])
                st.write(post["contenu"])
                if post["photo"]:
                    st.image(post["photo"], use_container_width=True)
                st.caption(post["date_post"])

    # ---------------- PONEYS ----------------

    elif menu == "Nos poneys":
        st.header("Nos poneys")
        ponies = rows(
            "SELECT * FROM ponies WHERE actif=1 ORDER BY nom"
        )

        if not ponies:
            st.info("Les fiches des poneys seront bientôt disponibles.")

        cols = st.columns(3)
        for i, pony in enumerate(ponies):
            with cols[i % 3]:
                with st.container(border=True):
                    st.subheader("🐴 " + pony["nom"])
                    if pony["photo"]:
                        st.image(pony["photo"], use_container_width=True)
                    st.write("Âge :", pony["age"] or "Non renseigné")
                    st.write(pony["description"] or "")

    # ---------------- PLANNING ----------------

    elif menu == "Planning":
        st.header("Planning hebdomadaire")
        lessons = rows(
            """SELECT * FROM lessons
            ORDER BY
            CASE jour
                WHEN 'Lundi' THEN 1
                WHEN 'Mardi' THEN 2
                WHEN 'Mercredi' THEN 3
                WHEN 'Jeudi' THEN 4
                WHEN 'Vendredi' THEN 5
                WHEN 'Samedi' THEN 6
                WHEN 'Dimanche' THEN 7
            END, heure"""
        )

        if not lessons:
            st.info("Le planning sera bientôt disponible.")
        for lesson in lessons:
            with st.container(border=True):
                st.write(
                    f"**{lesson['jour']} — {lesson['heure']}**"
                )
                st.write(
                    f"Niveau : {lesson['niveau']} | "
                    f"Durée : {lesson['duree']} min | "
                    f"Places : {lesson['places']}"
                )

    # ---------------- STAGES ----------------

    elif menu == "Stages":
        st.header("Stages")
        stages = rows("SELECT * FROM stages ORDER BY date_stage")

        if not stages:
            st.info("Aucun stage publié pour le moment.")

        for stage in stages:
            with st.container(border=True):
                st.subheader(stage["nom"])
                st.write("Discipline :", stage["discipline"])
                st.write("Date :", stage["date_stage"])
                st.write("Horaire :", stage["horaire"])
                st.write("Niveau minimum :", stage["niveau"])
                st.write("Places :", stage["places"])
                st.write("Tarif :", stage["tarif"], "€")

    # ---------------- EVENEMENTS ----------------

    elif menu == "Concours et événements":
        st.header("Concours et événements")

        events = rows(
            "SELECT * FROM events ORDER BY date_event"
        )

        if not events:
            st.info("Aucun événement publié pour le moment.")

        for event in events:
            with st.container(border=True):
                st.subheader(event["nom"])
                st.write("Date :", event["date_event"])
                st.write(event["description"])
                st.write("Tarif :", event["tarif"], "€")

    # ---------------- ACTUALITES ----------------

    elif menu == "Actualités":
        st.header("Les actualités du club")

        for post in rows(
            "SELECT * FROM posts ORDER BY id DESC"
        ):
            with st.container(border=True):
                st.subheader(post["titre"])
                st.caption(post["date_post"])
                st.write(post["contenu"])
                if post["photo"]:
                    st.image(post["photo"], use_container_width=True)

    # ---------------- BALADES ----------------

    elif menu == "Balades":
        st.header("Réserver une balade à poney")
        st.write("Remplissez le formulaire pour demander une réservation.")

        with st.form("public_ride"):
            nom = st.text_input("Nom du responsable")
            prenom = st.text_input("Prénom du responsable")
            enfant = st.text_input("Prénom de l'enfant")
            telephone = st.text_input("Numéro de téléphone")
            email = st.text_input("Adresse mail")
            jour = st.date_input("Date souhaitée", min_value=date.today())
            heure = st.selectbox(
                "Horaire souhaité",
                ["10h00", "11h00", "14h00", "15h00", "16h00"]
            )
            tarif = st.number_input("Tarif annoncé (€)", min_value=0.0)
            ok = st.form_submit_button("Envoyer la demande")

            if ok:
                if not all([nom, prenom, enfant, telephone, email]):
                    st.error("Merci de remplir tous les champs.")
                else:
                    execute(
                        """INSERT INTO rides
                        (nom_responsable, telephone, email,
                        prenom_enfant, date_balade, horaire, tarif)
                        VALUES (?, ?, ?, ?, ?, ?, ?)""",
                        (
                            nom + " " + prenom,
                            telephone,
                            email,
                            enfant,
                            str(jour),
                            heure,
                            tarif
                        )
                    )
                    st.success("Demande envoyée au club !")

    
    # ---------------- CONNEXION ----------------

    elif menu == "Connexion":
        st.header("Connexion")

        type_compte = st.radio(
            "Je suis :",
            ["Famille", "Élève", "Coach", "Palefrenier"],
            horizontal=True
        )

        student_course_id = None
        student_first_name = ""
        student_last_name = ""
        if type_compte == "Élève":
            student_first_name = st.text_input("Prénom de l'élève")
            student_last_name = st.text_input("Nom de famille de l'élève")
            student_courses = rows("SELECT id, jour, heure, niveau FROM lessons ORDER BY jour, heure")
            student_course_options = {
                f"{x['jour']} - {x['heure']} - {x['niveau']}": x["id"]
                for x in student_courses
            }
            if student_course_options:
                selected_course = st.selectbox("Cours habituel", list(student_course_options.keys()))
                student_course_id = student_course_options[selected_course]
            else:
                st.warning("Aucun cours n'est encore publié.")

        with st.form("login_form"):
            identifiant = st.text_input("Identifiant") if type_compte != "Élève" else ""
            password = st.text_input("Mot de passe / code élève", type="password")
            ok = st.form_submit_button("Se connecter")

            if ok:

                if type_compte == "Famille":
                    user = one(
                        "SELECT * FROM families WHERE username=?",
                        (identifiant.strip(),)
                    )

                    if user and check_password(password, user["password"]):
                        st.session_state.role = "family"
                        st.session_state.user_id = user["id"]
                        st.session_state.username = user["username"]
                        st.rerun()
                    else:
                        st.error("Identifiant ou mot de passe incorrect.")

                elif type_compte == "Élève":
                    if not student_first_name.strip() or not student_last_name.strip() or student_course_id is None:
                        st.error("Indique ton prénom, ton nom et ton cours habituel.")
                    else:
                        student = one(
                            """SELECT c.*, a.lesson_id, sa.pin_hash
                            FROM children c
                            JOIN assignments a ON a.child_id=c.id
                            JOIN student_accounts sa ON sa.child_id=c.id
                            WHERE LOWER(c.prenom)=LOWER(?) AND LOWER(COALESCE(c.nom,''))=LOWER(?)
                            AND a.lesson_id=? ORDER BY a.id DESC LIMIT 1""",
                            (student_first_name.strip(), student_last_name.strip(), student_course_id)
                        )
                        if student and check_password(password, student["pin_hash"]):
                            st.session_state.role = "student"
                            st.session_state.user_id = student["id"]
                            st.session_state.username = student["prenom"] + " " + (student["nom"] or "")
                            st.rerun()
                        else:
                            st.error("Élève introuvable, cours incorrect ou code invalide. Demande ton code au coach.")

                elif type_compte == "Coach":
                    user = one(
                        "SELECT * FROM coaches WHERE username=?",
                        (identifiant.strip(),)
                    )

                    if user and check_password(password, user["password"]):
                        st.session_state.role = "coach"
                        st.session_state.user_id = user["id"]
                        st.session_state.username = user["username"]
                        st.rerun()
                    else:
                        st.error("Identifiant ou mot de passe incorrect.")

                elif type_compte == "Palefrenier":
                    staff = one(
                        "SELECT * FROM stable_staff WHERE username=? AND actif=1",
                        (identifiant.strip(),)
                    )

                    if staff and check_password(password, staff["password"]):
                        st.session_state.role = "stable_staff"
                        st.session_state.staff_id = staff["id"]
                        st.session_state.username = staff["username"]
                        st.rerun()
                    else:
                        st.error("Identifiant ou mot de passe incorrect.")

    # ---------------- CREATION FAMILLE ----------------

    elif menu == "Créer un compte":
        st.header("Créer un compte famille")

        with st.form("family_register"):
            nom = st.text_input("Nom du responsable")
            email = st.text_input("Adresse mail")
            telephone = st.text_input("Numéro de téléphone")
            username = st.text_input("Choisir un identifiant")
            password = st.text_input("Choisir un mot de passe", type="password")
            confirm = st.text_input("Confirmer le mot de passe", type="password")
            ok = st.form_submit_button("Créer mon compte")

            if ok:
                if not all([nom, email, telephone, username, password]):
                    st.error("Tous les champs sont obligatoires.")
                elif len(password) < 8:
                    st.error("Le mot de passe doit contenir au moins 8 caractères.")
                elif password != confirm:
                    st.error("Les deux mots de passe sont différents.")
                elif one(
                    "SELECT id FROM families WHERE username=?",
                    (username.strip(),)
                ):
                    st.error("Cet identifiant existe déjà.")
                else:
                    try:
                        execute(
                            """INSERT INTO families
                            (nom,email,telephone,username,password)
                            VALUES (?,?,?,?,?)""",
                            (
                                nom, email, telephone,
                                username.strip(),
                                hash_password(password)
                            )
                        )
                        st.success(
                            "Compte créé ! Vous pouvez maintenant vous connecter."
                        )
                    except psycopg.Error:
                        st.error("Impossible de créer le compte.")


# =========================================================
# ESPACE FAMILLE
# =========================================================

def family_page():

    is_student = st.session_state.role == "student"
    if is_student:
        student_child = one("SELECT * FROM children WHERE id=?", (st.session_state.user_id,))
        if not student_child:
            st.error("Compte élève introuvable.")
            return
        family_id = student_child["family_id"]
        family = one("SELECT * FROM families WHERE id=?", (family_id,)) if family_id else None
        st.header("Espace élève")
        st.write("Bienvenue", student_child["prenom"])
    else:
        family_id = st.session_state.user_id
        family = one("SELECT * FROM families WHERE id=?", (family_id,))
        st.header("Espace famille")
        st.write("Bienvenue", family["nom"] if family else "")

    tabs = st.tabs([
        "Mes enfants", "Ajouter un enfant", "Mes cours",
        "Absences et rattrapages", "Demi-pension",
        "Stages et événements", "Notifications", "Paiements", "Sondages"
    ])

    # ---------------- ENFANTS ----------------

    with tabs[0]:
        children = ([student_child] if is_student else rows(
            "SELECT * FROM children WHERE family_id=?", (family_id,)
        ))

        if not children:
            st.info("Ajoutez votre premier enfant dans l'onglet suivant.")

        for child in children:
            with st.container(border=True):
                st.subheader(child["prenom"])
                st.write("Âge :", child["age"])
                st.write("Galop :", child["galop"])
                if child["photo"]:
                    st.image(child["photo"], width=180)

                now_fr = datetime.now(ZoneInfo("Europe/Paris"))
                child_lessons_today = rows("""SELECT lessons.id FROM assignments
                    JOIN lessons ON lessons.id=assignments.lesson_id
                    WHERE assignments.child_id=? AND lessons.jour=?""",
                    (child["id"], ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"][now_fr.weekday()]))
                if child_lessons_today and now_fr.hour >= 6:
                    lesson_ids_today = [x["id"] for x in child_lessons_today]
                    pony = one("""SELECT p.nom FROM daily_assignments da
                        JOIN ponies p ON p.id=da.pony_id
                        JOIN lessons l ON l.id=da.lesson_id
                        WHERE da.child_id=? AND da.date_cours=? AND l.jour=?
                        ORDER BY l.heure LIMIT 1""",
                        (child["id"], now_fr.date().isoformat(), ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"][now_fr.weekday()]))
                    if not pony:
                        pony = one("""SELECT p.nom FROM assignments a
                            JOIN ponies p ON p.id=a.pony_id
                            WHERE a.child_id=? AND a.lesson_id IN (SELECT id FROM lessons WHERE jour=?)
                            ORDER BY a.id DESC LIMIT 1""",
                            (child["id"], ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"][now_fr.weekday()]))
                    st.write("Monture du jour :", pony["nom"] if pony else "Pas encore attribuée")
                else:
                    st.info("Ta monture sera révélée le matin de ton cours, à partir de 6 h.")

    
    # ---------------- AJOUT ENFANT ----------------

    with tabs[1]:
        if is_student:
            st.info("Cette rubrique est réservée au responsable de famille.")
        else:
            with st.form("add_child"):
                prenom = st.text_input("Prénom de l'enfant")
                nom = st.text_input("Nom de famille de l'enfant")
                age = st.number_input(
                    "Âge", min_value=2, max_value=99, value=8
                )
                galop = st.selectbox(
                    "Niveau",
                    ["Débutant", "Galop 1", "Galop 2", "Galop 3",
                     "Galop 4", "Galop 5", "Galop 6", "Galop 7"]
                )
                photo = st.text_input("Lien de la photo (facultatif)")

                ok = st.form_submit_button("Ajouter l'enfant")

                if ok:
                    if prenom.strip() and nom.strip():
                        execute(
                            """INSERT INTO children
                            (family_id, prenom, nom, age, galop, photo)
                            VALUES (?, ?, ?, ?, ?, ?)""",
                            (family_id, prenom.strip(), nom.strip(),
                             age, galop, photo)
                        )
                        st.success("Enfant ajouté.")
                        st.rerun()
                    else:
                        st.error("Indique le prénom et le nom.")
    # ---------------- COURS ----------------

    with tabs[2]:
        children = ([student_child] if is_student else rows(
            "SELECT * FROM children WHERE family_id=?", (family_id,)
        ))

        for child in children:
            st.subheader(child["prenom"])
            assigned = rows(
                """SELECT lessons.*, assignments.pony_id, ponies.nom AS poney_habituel
                FROM assignments
                JOIN lessons ON lessons.id=assignments.lesson_id
                LEFT JOIN ponies ON ponies.id=assignments.pony_id
                WHERE assignments.child_id=?""",
                (child["id"],)
            )

            if not assigned:
                st.info("Aucun cours attribué pour le moment.")

            for lesson in assigned:
                st.write(
                    f"{lesson['jour']} à {lesson['heure']} — {lesson['niveau']}"
                )
                now_fr = datetime.now(ZoneInfo("Europe/Paris"))
                today_name = ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"][now_fr.weekday()]
                if lesson["jour"] == today_name and now_fr.hour >= 6:
                    daily_mount = one("""SELECT p.nom FROM daily_assignments da
                        JOIN ponies p ON p.id=da.pony_id
                        WHERE da.child_id=? AND da.lesson_id=? AND da.date_cours=?""",
                        (child["id"], lesson["id"], now_fr.date().isoformat()))
                    st.caption("Monture du jour : " + (daily_mount["nom"] if daily_mount else (lesson["poney_habituel"] or "À définir")))
                else:
                    st.caption("Monture dévoilée le matin du cours, à partir de 6 h.")

    # ---------------- ABSENCES ----------------

    with tabs[3]:
        children = ([student_child] if is_student else rows(
            "SELECT * FROM children WHERE family_id=?", (family_id,)
        ))

        if children:
            with st.form("absence_request"):
                child_names = {
                    c["prenom"]: c["id"] for c in children
                }
                child_name = st.selectbox(
                    "Enfant",
                    list(child_names.keys())
                )
                kind = st.selectbox(
                    "Demande",
                    ["Absence", "Rattrapage"]
                )
                absence_day = st.date_input("Date du cours concerné", value=date.today())
                details = st.text_area("Précisions (facultatif)")
                ok = st.form_submit_button("Envoyer la demande")

                if ok:
                    execute(
                        """INSERT INTO requests
                        (family_id,child_id,type,details,created,absence_date)
                        VALUES (?,?,?,?,?,?)""",
                        (
                            family_id, child_names[child_name], kind, details,
                            datetime.now().isoformat(), absence_day.isoformat()
                        )
                    )
                    st.success("Demande envoyée.")
                    st.rerun()
        else:
            st.info("Ajoutez d'abord un enfant.")

        st.caption(
            "Les demandes doivent être envoyées au moins 24 heures avant le cours."
        )

        if is_student:
            requests_to_show = rows("SELECT * FROM requests WHERE child_id=? ORDER BY id DESC", (student_child["id"],))
        else:
            requests_to_show = rows("SELECT * FROM requests WHERE family_id=? ORDER BY id DESC", (family_id,))
        for req in requests_to_show:
            st.write(
                req["type"], " — ", req["absence_date"] or "Date non précisée",
                " — ", req["details"], " — Statut :", req["statut"]
            )
            if req.get("rattrapage_date"):
                makeup = one("SELECT jour,heure,niveau FROM lessons WHERE id=?", (req.get("rattrapage_lesson_id"),))
                st.success("Rattrapage proposé : " + req["rattrapage_date"] + (f" — {makeup['jour']} {makeup['heure']} ({makeup['niveau']})" if makeup else ""))

   
    # ---------------- DP ----------------

    with tabs[4]:
        st.subheader("Demander une demi-pension")

        children = ([student_child] if is_student else rows(
            "SELECT * FROM children WHERE family_id=?", (family_id,)
        ))

        lessons = rows(
            "SELECT * FROM lessons ORDER BY jour, heure"
        )

        if children and lessons:

            with st.form("dp_request"):

                child_names = {
                    c["prenom"]: c["id"] for c in children
                }

                child_name = st.selectbox(
                    "Enfant concerné",
                    list(child_names.keys())
                )

                pony_rows = rows(
                    "SELECT nom FROM ponies ORDER BY nom"
                )

                pony_names = [
                    p["nom"] for p in pony_rows
                ]

                if pony_names:
                    poney_souhaite = st.selectbox(
                        "Poney ou cheval souhaité pour la DP",
                        pony_names
                    )
                else:
                    poney_souhaite = ""
                    st.warning(
                        "Aucun poney n'est encore enregistré."
                    )

                lesson_options = {
                    f"{l['jour']} - {l['heure']} - {l['niveau']}": l["id"]
                    for l in lessons
                }

                selected = st.multiselect(
                    "Choisissez les 3 cours de la semaine",
                    list(lesson_options.keys())
                )

                ok = st.form_submit_button(
                    "Envoyer ma demande de DP"
                )

            if ok:

                if len(selected) != 3:
                    st.error(
                        "Il faut sélectionner exactement 3 cours."
                    )

                else:
                    existing = one(
                        """
                        SELECT id FROM dp_requests
                        WHERE family_id=? AND child_id=?
                        AND statut='En attente'
                        """,
                        (
                            family_id,
                            child_names[child_name]
                        )
                    )

                    if existing:
                        st.error(
                            "Une demande est déjà en attente."
                        )

                    else:
                        course_ids = [
                            lesson_options[x] for x in selected
                        ]

                        execute(
                            """
                            INSERT INTO dp_requests
                            (family_id, child_id, courses, poney_souhaite)
                            VALUES (?, ?, ?, ?)
                            """,
                            (
                                family_id,
                                child_names[child_name],
                                json.dumps(course_ids),
                                poney_souhaite
                            )
                        )

                        st.success(
                            "Demande envoyée. Elle doit être validée par un coach."
                        )
                        st.rerun()

        else:
            st.info(
                "Il faut un enfant et des cours publiés."
            )

        st.divider()
        st.subheader("Mes demandes de demi-pension")

        for dp in rows(
            "SELECT * FROM dp_requests WHERE family_id=?",
            (family_id,)
        ):
            st.write("Statut :", dp["statut"])

            st.write(
                "Poney ou cheval souhaité :",
                dp["poney_souhaite"] or "Non renseigné"
            )

    # ---------------- STAGES ET EVENEMENTS ----------------

    with tabs[5]:
        children = ([student_child] if is_student else rows(
            "SELECT * FROM children WHERE family_id=?", (family_id,)
        ))

        st.subheader("Inscription aux stages")

        stages = rows("SELECT * FROM stages ORDER BY date_stage")

        if children and stages:
            with st.form("register_stage"):
                child_names = {
                    c["prenom"]: c["id"] for c in children
                }
                child_name = st.selectbox(
                    "Enfant",
                    list(child_names.keys()),
                    key="stage_child"
                )

                stage_names = {
                    f"{s['nom']} - {s['date_stage']}": s["id"]
                    for s in stages
                }
                stage_name = st.selectbox(
                    "Stage",
                    list(stage_names.keys())
                )

                ok = st.form_submit_button("S'inscrire au stage")

                if ok:
                    execute(
                        """INSERT INTO registrations
                        (family_id,child_id,type,item_id)
                        VALUES (?,?,?,?)""",
                        (
                            family_id,
                            child_names[child_name],
                            "stage",
                            stage_names[stage_name]
                        )
                    )
                    st.success("Demande d'inscription envoyée.")

        st.divider()
        st.subheader("Inscription aux événements")

        events = rows("SELECT * FROM events ORDER BY date_event")

        if children and events:
            with st.form("register_event"):
                child_names = {
                    c["prenom"]: c["id"] for c in children
                }
                child_name = st.selectbox(
                    "Enfant",
                    list(child_names.keys()),
                    key="event_child"
                )
                event_names = {
                    f"{e['nom']} - {e['date_event']}": e["id"]
                    for e in events
                }
                event_name = st.selectbox(
                    "Événement",
                    list(event_names.keys())
                )
                ok = st.form_submit_button("S'inscrire à l'événement")

                if ok:
                    execute(
                        """INSERT INTO registrations
                        (family_id,child_id,type,item_id)
                        VALUES (?,?,?,?)""",
                        (
                            family_id,
                            child_names[child_name],
                            "evenement",
                            event_names[event_name]
                        )
                    )
                    st.success("Inscription envoyée.")

        # ---------------- MES INSCRIPTIONS ET PAIEMENTS STAGES ----------------
        st.divider()
        st.subheader("Mes inscriptions aux stages et événements")
        if is_student:
            registrations_to_show = rows("SELECT * FROM registrations WHERE child_id=? ORDER BY id DESC", (student_child["id"],))
        else:
            registrations_to_show = rows("SELECT * FROM registrations WHERE family_id=? ORDER BY id DESC", (family_id,))
        if not registrations_to_show:
            st.caption("Aucune inscription enregistrée pour le moment.")
        for reg in registrations_to_show:
            if reg["type"] == "stage":
                item = one("SELECT nom AS label, date_stage AS date_item FROM stages WHERE id=?", (reg["item_id"],))
            else:
                item = one("SELECT nom AS label, date_event AS date_item FROM events WHERE id=?", (reg["item_id"],))
            if item:
                st.write(f"{item['label']} — {item['date_item']} — Inscription : {reg['statut']} — Paiement : {reg.get('paiement_statut') or 'À payer'}")

    # ---------------- NOTIFICATIONS ----------------

    with tabs[6]:
        notifications = rows(
            """SELECT * FROM notifications
            WHERE family_id=? ORDER BY id DESC""",
            (family_id,)
        )

        if not notifications:
            st.info("Aucune notification pour le moment.")

        for notification in notifications:
            with st.container(border=True):
                st.write(notification["message"])
                st.caption(notification["date_creation"])

    # ---------------- PAIEMENTS ----------------
    with tabs[7]:
        st.subheader("Mes paiements")
        visible_children = [student_child] if is_student else rows(
            "SELECT * FROM children WHERE family_id=? ORDER BY prenom", (family_id,)
        )
        for child in visible_children:
            st.markdown(f"**{child['prenom']} {child.get('nom') or ''}**")
            records = rows("SELECT * FROM payments WHERE child_id=? ORDER BY id DESC", (child["id"],))
            if not records:
                st.info("Aucun paiement enregistré.")
            for payment in records:
                st.write(f"{payment['label']} — {payment['amount']:.2f} € — **{payment['statut']}**")

    # ---------------- SONDAGES ----------------
    with tabs[8]:
        st.subheader("Sondages du club")
        visible_children = [student_child] if is_student else rows(
            "SELECT * FROM children WHERE family_id=? ORDER BY prenom", (family_id,)
        )
        active_polls = rows("SELECT * FROM polls WHERE active=1 ORDER BY id DESC")
        if not active_polls:
            st.info("Aucun sondage en cours.")
        for poll in active_polls:
            with st.container(border=True):
                st.write("**" + poll["question"] + "**")
                options = rows("SELECT * FROM poll_options WHERE poll_id=? ORDER BY id", (poll["id"],))
                for child in visible_children:
                    existing_vote = one("SELECT id, option_id FROM poll_votes WHERE poll_id=? AND child_id=?", (poll["id"], child["id"]))
                    if options:
                        option_map = {o["option_text"]: o["id"] for o in options}
                        if existing_vote:
                            chosen = next((o["option_text"] for o in options if o["id"] == existing_vote["option_id"]), None)
                            st.success(f"{child['prenom']} : réponse enregistrée — {chosen}")
                        else:
                            selected = st.radio(f"Réponse de {child['prenom']}", list(option_map.keys()), key=f"poll_{poll['id']}_{child['id']}")
                            if st.button("Envoyer ma réponse", key=f"vote_{poll['id']}_{child['id']}"):
                                execute("INSERT INTO poll_votes (poll_id, option_id, child_id, created_at) VALUES (?,?,?,?) ON CONFLICT (poll_id, child_id) DO UPDATE SET option_id=EXCLUDED.option_id, created_at=EXCLUDED.created_at", (poll["id"], option_map[selected], child["id"], datetime.now().isoformat()))
                                st.success("Réponse enregistrée.")
                                st.rerun()


def stable_staff_page():
    st.title("🐴 Espace palefrenier")

    staff_id = st.session_state.get("staff_id")

    staff = one(
        "SELECT * FROM stable_staff WHERE id=? AND actif=1",
        (staff_id,)
    )

    if not staff:
        st.error("Compte palefrenier introuvable.")
        return

    st.subheader("Bonjour " + staff["nom"] + " !")

    st.divider()
    st.subheader("Mes tâches")

    tasks = rows(
        """SELECT * FROM stable_tasks
        WHERE staff_id=?
        ORDER BY date_tache""",
        (staff_id,)
    )

    if not tasks:
        st.info("Aucune tâche pour le moment.")

    for task in tasks:
        with st.container(border=True):
            st.write("**" + task["titre"] + "**")
            st.write(task["description"] or "")
            st.write("Date :", task["date_tache"] or "Non définie")
            st.write("Statut :", task["statut"])

            if task["statut"] != "Terminée":
                if st.button(
                    "Terminer cette tâche",
                    key=f"finish_{task['id']}"
                ):
                    execute(
                        "UPDATE stable_tasks SET statut='Terminée' WHERE id=?",
                        (task["id"],)
                    )
                    st.rerun()

    st.divider()

    if st.button("Se déconnecter"):
        st.session_state.role = "public"
        st.session_state.pop("staff_id", None)
        st.rerun()


def coach_page():
    # =========================================================
    # ESPACE COACH
    # =========================================================
    
    section_titles = [
        "Tableau de bord", "Cavaliers", "Poneys", "Planning",
        "Demi-pension", "Demandes / absences", "Stages", "Événements",
        "Actualités", "Balades", "Attributions du jour + PDF",
        "Gestion des équidés", "Limites d'heures", "Pensions complètes",
        "Palefreniers", "Sauvegardes", "Paiements", "Sondages",
        "Comptes élèves", "Mes cours personnels", "IA – Générateur d’exercices"
    ]
    st.header("Espace coach")
    st.caption("Choisis une rubrique : elle s'ouvre dans une grande fenêtre.")
    for debut in range(0, len(section_titles), 3):
        colonnes = st.columns(3)
        for colonne, index in zip(colonnes, range(debut, min(debut + 3, len(section_titles)))):
            if colonne.button("●  " + section_titles[index], key=f"coach_menu_{index}", use_container_width=True):
                st.session_state["coach_open_section"] = index
                st.rerun()

# ---------------- TABLEAU DE BORD ----------------

    @st.dialog("Tableau de bord", width="large")
    def _coach_section_0():
        if st.button("← Retour aux rubriques", key="coach_back_0"):
            st.session_state["coach_open_section"] = None
            st.rerun()

        c1, c2, c3, c4 = st.columns(4)

        c1.metric("Familles", len(rows("SELECT id FROM families")))
        c2.metric("Enfants", len(rows("SELECT id FROM children")))
        c3.metric("Poneys", len(rows("SELECT id FROM ponies")))
        c4.metric("Cours", len(rows("SELECT id FROM lessons")))

        st.subheader("Demandes en attente")

        st.write(
            "Absences et rattrapages :",
            len(rows(
                "SELECT id FROM requests WHERE statut='En attente'"
            ))
        )

        st.write(
            "Demi-pensions :",
            len(rows(
                "SELECT id FROM dp_requests WHERE statut='En attente'"
            ))
        )
    

# ---------------- CAVALIERS ----------------

    @st.dialog("Cavaliers", width="large")
    def _coach_section_1():
        if st.button("← Retour aux rubriques", key="coach_back_1"):
            st.session_state["coach_open_section"] = None
            st.rerun()

        st.subheader("Liste des cavaliers")
        st.divider()

        # =====================================================
        # AJOUTER UN CAVALIER
        # =====================================================

        st.subheader("Ajouter un cavalier")

        families = rows(
            "SELECT id, nom FROM families ORDER BY nom"
        )

        lessons = rows(
            "SELECT * FROM lessons ORDER BY jour, heure"
        )

        if families:

            family_options = {
                f["nom"] + " (ID " + str(f["id"]) + ")": f["id"]
                for f in families
            }

            course_options = {
                "Aucun cours pour le moment": None
            }

            for lesson in lessons:
                label = (
                    f"{lesson['jour']} - {lesson['heure']} - "
                    f"{lesson['niveau']} (cours n°{lesson['id']})"
                )
                course_options[label] = lesson["id"]

            with st.form("ajouter_cavalier_coach"):

                famille = st.selectbox(
                    "Famille",
                    list(family_options.keys())
                )

                prenom = st.text_input("Prénom du cavalier")
                nom = st.text_input("Nom de famille du cavalier")

                age = st.number_input(
                    "Âge",
                    min_value=2,
                    max_value=99,
                    value=8
                )

                galop = st.selectbox(
                    "Niveau",
                    [
                        "Débutant", "Galop 1", "Galop 2",
                        "Galop 3", "Galop 4", "Galop 5",
                        "Galop 6", "Galop 7"
                    ]
                )

                photo = st.text_input(
                    "Lien de la photo (facultatif)"
                )

                cours_choisis = st.multiselect(
                    "Cours à attribuer (plusieurs possibles)",
                    list(course_options.keys()),
                    default=[],
                    help="Tu peux sélectionner plusieurs cours pour ce cavalier."
                )

                ajouter = st.form_submit_button(
                    "Ajouter le cavalier et ses cours"
                )

                if ajouter:

                    if prenom.strip() and nom.strip():

                        nouvel_id = insert_id(
                            """INSERT INTO children
                            (family_id, prenom, nom, age, galop, photo)
                            VALUES (?, ?, ?, ?, ?, ?) RETURNING id""",
                            (
                                family_options[famille],
                                prenom.strip(),
                                nom.strip(),
                                age,
                                galop,
                                photo
                            )
                        )
                        cours_ids = [
                            course_options[label]
                            for label in cours_choisis
                            if course_options[label] is not None
                        ]

                        for cours_id in cours_ids:
                            execute(
                                """INSERT INTO assignments
                                (child_id, pony_id, lesson_id)
                                VALUES (?, NULL, ?)""",
                                (nouvel_id, cours_id)
                            )

                        if cours_ids:
                            st.success(
                                f"Cavalier ajouté et inscrit à {len(cours_ids)} cours !"
                            )
                        else:
                            st.success("Cavalier ajouté sans cours.")

                        st.rerun()

                    else:
                        st.error(
                            "Indique le prénom et le nom du cavalier."
                        )

        else:
            st.warning(
                "Il faut d'abord créer une famille."
            )

        st.divider()

        # =====================================================
        # LISTE DES CAVALIERS ET LEURS COURS
        # =====================================================

        st.subheader("Cavaliers inscrits")

        children = rows("""
            SELECT children.*, families.nom AS famille
            FROM children
            LEFT JOIN families ON families.id = children.family_id
            ORDER BY children.prenom
        """)

        for child in children:

            with st.container(border=True):

                st.write(
                    f"**{child['prenom']} {child['nom'] or ''}**"
                )

                st.write(
                    f"{child['age']} ans — {child['galop']}"
                )

                st.write(
                    "Famille :",
                    child["famille"] or "Inconnue"
                )

                if child["photo"]:
                    st.image(child["photo"], width=130)

                # ---------------------------------------------
                # COURS ACTUEL DU CAVALIER
                # ---------------------------------------------

                attributions = rows("""
                    SELECT assignments.id AS assignment_id,
                           assignments.pony_id,
                           assignments.lesson_id,
                           lessons.jour,
                           lessons.heure,
                           lessons.niveau
                    FROM assignments
                    LEFT JOIN lessons
                    ON lessons.id = assignments.lesson_id
                    WHERE assignments.child_id = ?
                    ORDER BY lessons.jour, lessons.heure, assignments.id
                """, (child["id"],))

                if attributions:
                    st.success("Cours attribués :")
                    for attribution_item in attributions:
                        if attribution_item["jour"]:
                            st.write(
                                f"• {attribution_item['jour']} à "
                                f"{attribution_item['heure']} — "
                                f"{attribution_item['niveau']}"
                            )
                else:
                    st.info("Aucun cours attribué.")

                # ---------------------------------------------
                # ATTRIBUTION DU PONEY ET DU COURS
                # ---------------------------------------------

                ponies = rows(
                    "SELECT id, nom FROM ponies "
                    "WHERE actif=1 ORDER BY nom"
                )

                lessons_child = rows(
                    "SELECT id, jour, heure, niveau "
                    "FROM lessons ORDER BY jour, heure"
                )

                if ponies and lessons_child:

                    pony_map = {
                        p["nom"]: p["id"]
                        for p in ponies
                    }

                    lesson_map = {
                        f"{l['jour']} - {l['heure']} - {l['niveau']}": l["id"]
                        for l in lessons_child
                    }

                    with st.form(
                        f"assign_{child['id']}"
                    ):

                        pony_name = st.selectbox(
                            "Attribuer un poney",
                            list(pony_map.keys()),
                            key=f"pony_{child['id']}"
                        )

                        current_lesson_ids = {
                            int(a["lesson_id"]) for a in attributions
                            if a["lesson_id"] is not None
                        }
                        default_lesson_names = [
                            label for label, lesson_id in lesson_map.items()
                            if int(lesson_id) in current_lesson_ids
                        ]
                        lesson_names = st.multiselect(
                            "Cours du cavalier (plusieurs possibles)",
                            list(lesson_map.keys()),
                            default=default_lesson_names,
                            key=f"lessons_{child['id']}"
                        )

                        autorisation_exceptionnelle = st.checkbox(
                            "Autoriser exceptionnellement un autre cavalier "
                            "à monter ce cheval en pension complète"
                        )

                        enregistrer = st.form_submit_button(
                            "Enregistrer les attributions"
                        )

                        if enregistrer:

                            target_pony_id = pony_map[pony_name]
                            selected_lesson_ids = {
                                int(lesson_map[label]) for label in lesson_names
                            }
                            existing_by_lesson = {
                                int(a["lesson_id"]): a
                                for a in attributions
                                if a["lesson_id"] is not None
                            }

                            # Vérifier la limite hebdomadaire en tenant compte
                            # de toutes les attributions existantes du cavalier.
                            current_pony_minutes = equid_weekly_minutes(target_pony_id)
                            excluded_minutes = 0
                            for a in attributions:
                                if a["pony_id"] == target_pony_id and a["lesson_id"] is not None:
                                    lesson_info = one(
                                        "SELECT duree FROM lessons WHERE id=?",
                                        (a["lesson_id"],)
                                    )
                                    excluded_minutes += int(lesson_info["duree"] or 0) if lesson_info else 0

                            selected_minutes = 0
                            for selected_id in selected_lesson_ids:
                                lesson_info = one(
                                    "SELECT duree FROM lessons WHERE id=?",
                                    (selected_id,)
                                )
                                selected_minutes += int(lesson_info["duree"] or 0) if lesson_info else 0

                            minutes_prevues = current_pony_minutes - excluded_minutes + selected_minutes
                            limite_minutes = equid_weekly_limit(target_pony_id)

                            if minutes_prevues > limite_minutes:
                                st.error(
                                    f"Attribution bloquée : {pony_name} dépasserait sa limite "
                                    f"de {limite_minutes / 60:.1f} h par semaine "
                                    f"({minutes_prevues / 60:.1f} h prévues). "
                                    "Modifie la limite dans « Limites d'heures » si nécessaire."
                                )
                            else:
                                pension = one(
                                    """SELECT child_id FROM full_boarding
                                    WHERE pony_id=?
                                    AND statut='Active'
                                    AND date_debut<=?
                                    AND date_fin>=?""",
                                    (target_pony_id, str(date.today()), str(date.today()))
                                )

                                if (pension and pension["child_id"] != child["id"]
                                    and not autorisation_exceptionnelle):
                                    st.warning(
                                        "Ce cheval est en pension complète. "
                                        "Coche l'autorisation exceptionnelle pour continuer."
                                    )
                                else:
                                    # Retirer uniquement les cours décochés.
                                    for old_lesson_id, old_assignment in existing_by_lesson.items():
                                        if old_lesson_id not in selected_lesson_ids:
                                            execute(
                                                "DELETE FROM assignments WHERE id=?",
                                                (old_assignment["assignment_id"],)
                                            )

                                    # Créer ou mettre à jour une attribution par cours.
                                    for selected_id in selected_lesson_ids:
                                        old_assignment = existing_by_lesson.get(selected_id)
                                        if old_assignment:
                                            execute(
                                                "UPDATE assignments SET pony_id=? WHERE id=?",
                                                (target_pony_id, old_assignment["assignment_id"])
                                            )
                                        else:
                                            execute(
                                                """INSERT INTO assignments
                                                (child_id, pony_id, lesson_id)
                                                VALUES (?, ?, ?)""",
                                                (child["id"], target_pony_id, selected_id)
                                            )

                                    st.success(
                                        f"Poney attribué et {len(selected_lesson_ids)} cours enregistrés."
                                    )
                                    st.rerun()

                # ---------------------------------------------
                # SUPPRESSION DU CAVALIER
                # ---------------------------------------------

                st.divider()

                if st.button(
                    "🗑️ Supprimer ce cavalier",
                    key=f"supprimer_{child['id']}"
                ):
                    st.session_state["cavalier_a_supprimer"] = child["id"]

                if st.session_state.get(
                    "cavalier_a_supprimer"
                ) == child["id"]:

                    st.warning(
                        "Attention : cette suppression est définitive."
                    )

                    if st.button(
                        "Confirmer la suppression",
                        key=f"confirmer_suppression_{child['id']}"
                    ):

                        execute(
                            "DELETE FROM assignments WHERE child_id=?",
                            (child["id"],)
                        )

                        execute(
                            "DELETE FROM pony_assignments WHERE child_id=?",
                            (child["id"],)
                        )

                        execute(
                            "DELETE FROM owner_horse_assignments WHERE child_id=?",
                            (child["id"],)
                        )

                        execute(
                            "DELETE FROM registrations WHERE child_id=?",
                            (child["id"],)
                        )
                        execute("DELETE FROM daily_assignments WHERE child_id=?", (child["id"],))
                        execute("DELETE FROM payments WHERE child_id=?", (child["id"],))
                        execute("DELETE FROM poll_votes WHERE child_id=?", (child["id"],))
                        execute("DELETE FROM student_accounts WHERE child_id=?", (child["id"],))

                        execute(
                            "DELETE FROM requests WHERE child_id=?",
                            (child["id"],)
                        )

                        execute(
                            "DELETE FROM dp_requests WHERE child_id=?",
                            (child["id"],)
                        )

                        execute(
                            "DELETE FROM full_boarding WHERE child_id=?",
                            (child["id"],)
                        )

                        execute(
                            "DELETE FROM children WHERE id=?",
                            (child["id"],)
                        )

                        st.session_state.pop(
                            "cavalier_a_supprimer", None
                        )

                        st.success("Cavalier supprimé.")
                        st.rerun()

                    if st.button(
                        "Annuler",
                        key=f"annuler_suppression_{child['id']}"
                    ):

                        st.session_state.pop(
                            "cavalier_a_supprimer", None
                        )
                        st.rerun()

    # ---------------- PONEYS ----------------

    @st.dialog("Poneys", width="large")
    def _coach_section_2():
        if st.button("← Retour aux rubriques", key="coach_back_2"):
            st.session_state["coach_open_section"] = None
            st.rerun()

        st.subheader("Ajouter un poney")

        with st.form("add_pony"):

            nom = st.text_input("Nom du poney")

            age = st.number_input(
                "Âge",
                min_value=0,
                max_value=50,
                value=5
            )

            description = st.text_area("Description et caractère")
            photo = st.text_input("Lien de la photo")

            ok = st.form_submit_button("Ajouter le poney")

            if ok:

                if nom.strip():

                    execute("""
                        INSERT INTO ponies
                        (nom,age,description,photo)
                        VALUES (?,?,?,?)
                    """, (nom, age, description, photo))

                    st.success("Poney ajouté.")
                    st.rerun()

                else:
                    st.error("Indique le nom.")

        st.divider()
        st.subheader("Poneys du club")

        for pony in rows("SELECT * FROM ponies ORDER BY nom"):

            with st.container(border=True):

                st.write("**" + pony["nom"] + "**")
                st.write(pony["description"])

                if pony["photo"]:
                    st.image(pony["photo"], width=150)

                if pony["actif"] == 1:

                    if st.button(
                        "Désactiver " + pony["nom"],
                        key=f"off_{pony['id']}"
                    ):

                        execute(
                            "UPDATE ponies SET actif=0 WHERE id=?",
                            (pony["id"],)
                        )

                        st.rerun()

                else:

                    if st.button(
                        "Réactiver " + pony["nom"],
                        key=f"on_{pony['id']}"
                    ):

                        execute(
                            "UPDATE ponies SET actif=1 WHERE id=?",
                            (pony["id"],)
                        )

                        st.rerun()

    # ---------------- PLANNING ----------------

    @st.dialog("Planning", width="large")
    def _coach_section_3():
        if st.button("← Retour aux rubriques", key="coach_back_3"):
            st.session_state["coach_open_section"] = None
            st.rerun()

        st.subheader("Créer un cours hebdomadaire")

        with st.form("add_lesson"):

            jour = st.selectbox(
                "Jour",
                ["Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi"]
            )

            heure = st.time_input("Heure")

            duree = st.number_input(
                "Durée en minutes",
                min_value=15,
                max_value=240,
                value=60
            )

            niveau = st.text_input("Niveau du cours")

            places = st.number_input(
                "Nombre de places",
                min_value=1,
                max_value=30,
                value=8
            )

            ok = st.form_submit_button("Ajouter au planning")

            if ok:

                execute("""
                    INSERT INTO lessons
                    (jour,heure,duree,niveau,places)
                    VALUES (?,?,?,?,?)
                """, (jour, str(heure), duree, niveau, places))

                st.success("Cours ajouté.")
                st.rerun()

        st.divider()
        st.subheader("Cours de la semaine")

        lessons = rows("SELECT * FROM lessons ORDER BY jour,heure")

        for lesson in lessons:

            with st.expander(
                f"{lesson['jour']} — {lesson['heure']} — {lesson['niveau']}"
            ):

                st.write("Durée :", lesson["duree"], "minutes")
                st.write("Places :", lesson["places"])

                with st.form(f"change_{lesson['id']}"):

                    date_cours = st.date_input(
                        "Date du cours concerné",
                        value=date.today(),
                        key=f"date_{lesson['id']}"
                    )

                    action = st.selectbox(
                        "Action",
                        ["Annuler ce cours", "Déplacer ce cours"],
                        key=f"action_{lesson['id']}"
                    )

                    nouvelle_date = st.date_input(
                        "Nouvelle date (si déplacement)",
                        value=date.today() + timedelta(days=1),
                        key=f"newdate_{lesson['id']}"
                    )

                    nouvelle_heure = st.time_input(
                        "Nouvelle heure",
                        key=f"newtime_{lesson['id']}"
                    )

                    message = st.text_input(
                        "Message aux familles",
                        key=f"msg_{lesson['id']}"
                    )

                    ok = st.form_submit_button("Confirmer")

                    if ok:

                        execute("""
                            INSERT INTO lesson_changes
                            (lesson_id,date_cours,action,nouvelle_date,
                            nouvelle_heure,message)
                            VALUES (?,?,?,?,?,?)
                        """, (
                            lesson["id"],
                            str(date_cours),
                            action,
                            str(nouvelle_date),
                            str(nouvelle_heure),
                            message
                        ))

                        assigned_families = rows("""
                            SELECT DISTINCT children.family_id
                            FROM assignments
                            JOIN children
                            ON children.id=assignments.child_id
                            WHERE assignments.lesson_id=?
                        """, (lesson["id"],))

                        notification = (
                            f"Cours du {date_cours} : {action}. {message}"
                        )

                        if action == "Déplacer ce cours":

                            notification += (
                                f" Nouveau créneau : "
                                f"{nouvelle_date} à {nouvelle_heure}."
                            )

                        for fam in assigned_families:

                            if fam["family_id"]:

                                notify_family(
                                    fam["family_id"],
                                    notification
                                )

                        st.success("Modification enregistrée.")
                        st.rerun()

                if st.button(
                    "Supprimer ce cours du planning",
                    key=f"delete_lesson_{lesson['id']}"
                ):

                    execute(
                        "DELETE FROM lessons WHERE id=?",
                        (lesson["id"],)
                    )

                    st.rerun()

        st.caption(
            "Les cours sont hebdomadaires. Une annulation ou un "
            "déplacement concerne uniquement la date choisie."
        )

    # ---------------- DEMI-PENSION ----------------

    @st.dialog("Demi-pension", width="large")
    def _coach_section_4():
        if st.button("← Retour aux rubriques", key="coach_back_4"):
            st.session_state["coach_open_section"] = None
            st.rerun()

        st.subheader("Demandes de demi-pension")

        for dp in rows(
            "SELECT * FROM dp_requests ORDER BY id DESC"
        ):

            child = one(
                "SELECT prenom FROM children WHERE id=?",
                (dp["child_id"],)
            )

            family = one(
                "SELECT nom FROM families WHERE id=?",
                (dp["family_id"],)
            )

            with st.container(border=True):

                st.write(
                    "Enfant :",
                    child["prenom"] if child else "Inconnu"
                )

                st.write(
                    "Famille :",
                    family["nom"] if family else "Inconnue"
                )

                st.write(
                    "Poney ou cheval souhaité :",
                    dp["poney_souhaite"] or "Non renseigné"
                )

                st.write("Statut :", dp["statut"])

                try:

                    ids = json.loads(dp["courses"])

                    for lesson_id in ids:

                        lesson = one(
                            "SELECT * FROM lessons WHERE id=?",
                            (lesson_id,)
                        )

                        if lesson:

                            st.write(
                                lesson["jour"],
                                lesson["heure"],
                                lesson["niveau"]
                            )

                except Exception:

                    st.write("Détails des cours indisponibles.")

                if dp["statut"] == "En attente":

                    a, b = st.columns(2)

                    if a.button(
                        "Valider",
                        key=f"dp_yes_{dp['id']}"
                    ):

                        execute(
                            "UPDATE dp_requests SET statut='Acceptée' WHERE id=?",
                            (dp["id"],)
                        )

                        notify_family(
                            dp["family_id"],
                            "Votre demande de demi-pension a été acceptée."
                        )

                        st.rerun()

                    if b.button(
                        "Refuser",
                        key=f"dp_no_{dp['id']}"
                    ):

                        execute(
                            "UPDATE dp_requests SET statut='Refusée' WHERE id=?",
                            (dp["id"],)
                        )

                        notify_family(
                            dp["family_id"],
                            "Votre demande de demi-pension a été refusée."
                        )

                        st.rerun()

    # ---------------- DEMANDES ----------------

    @st.dialog("Demandes / absences", width="large")
    def _coach_section_5():
        if st.button("← Retour aux rubriques", key="coach_back_5"):
            st.session_state["coach_open_section"] = None
            st.rerun()

        st.subheader("Absences et rattrapages")
        absence_filter_date = st.date_input("Afficher les absents du jour", value=date.today(), key="coach_absence_filter_date")
        absents_du_jour = rows("""SELECT c.prenom,c.nom,r.statut,r.details
            FROM requests r JOIN children c ON c.id=r.child_id
            WHERE r.type='Absence' AND r.absence_date=? ORDER BY c.prenom""", (absence_filter_date.isoformat(),))
        if absents_du_jour:
            st.markdown(f"**Absents signalés le {absence_filter_date.strftime('%d/%m/%Y')}**")
            for absent in absents_du_jour:
                st.write(f"• {absent['prenom']} {absent['nom'] or ''} — {absent['statut']}")
        else:
            st.caption("Aucune absence déclarée pour cette date.")
        st.divider()

        for req in rows("SELECT * FROM requests ORDER BY id DESC"):

            child = one(
                "SELECT prenom FROM children WHERE id=?",
                (req["child_id"],)
            )

            with st.container(border=True):

                st.write(
                    req["type"],
                    " — ",
                    child["prenom"] if child else "Enfant inconnu"
                )

                st.write("Date du cours :", req.get("absence_date") or "Non précisée")
                st.write(req["details"] or "")
                st.write("Statut :", req["statut"])
                if req["type"] == "Rattrapage":
                    available_lessons = rows("SELECT id,jour,heure,niveau FROM lessons ORDER BY jour,heure")
                    if available_lessons:
                        lesson_map = {f"{x['jour']} - {x['heure']} - {x['niveau']}": x["id"] for x in available_lessons}
                        selected_makeup = st.selectbox("Cours de rattrapage", list(lesson_map.keys()), key=f"makeup_lesson_{req['id']}")
                        makeup_date = st.date_input("Date du rattrapage", value=date.today(), key=f"makeup_date_{req['id']}")
                        if st.button("Affecter ce cours de rattrapage", key=f"assign_makeup_{req['id']}"):
                            execute("UPDATE requests SET statut='Rattrapage proposé', rattrapage_lesson_id=?, rattrapage_date=? WHERE id=?", (lesson_map[selected_makeup], makeup_date.isoformat(), req["id"]))
                            notify_family(req["family_id"], f"Un rattrapage vous est proposé le {makeup_date.strftime('%d/%m/%Y')}.")
                            st.rerun()
                if req["statut"] == "Rattrapage proposé":
                    a, b = st.columns(2)
                    if a.button("Valider le rattrapage", key=f"makeup_confirm_{req['id']}"):
                        execute("UPDATE requests SET statut='Rattrapage validé' WHERE id=?", (req["id"],))
                        notify_family(req["family_id"], "Votre rattrapage est confirmé.")
                        st.rerun()
                    if b.button("Refuser le rattrapage proposé", key=f"makeup_decline_{req['id']}"):
                        execute("UPDATE requests SET statut='Rattrapage refusé' WHERE id=?", (req["id"],))
                        notify_family(req["family_id"], "La proposition de rattrapage a été refusée.")
                        st.rerun()

                if req["statut"] == "En attente":
                    a, b = st.columns(2)
                    if req["type"] != "Rattrapage":
                        if a.button("Accepter", key=f"req_yes_{req['id']}"):
                            execute("UPDATE requests SET statut='Acceptée' WHERE id=?", (req["id"],))
                            notify_family(req["family_id"], "Votre demande d'absence a été acceptée.")
                            st.rerun()
                    if b.button("Refuser", key=f"req_no_{req['id']}"):
                        execute("UPDATE requests SET statut='Refusée' WHERE id=?", (req["id"],))
                        notify_family(req["family_id"], "Votre demande de " + req["type"] + " a été refusée.")
                        st.rerun()

    # ---------------- STAGES ----------------

    @st.dialog("Stages", width="large")
    def _coach_section_6():
        if st.button("← Retour aux rubriques", key="coach_back_6"):
            st.session_state["coach_open_section"] = None
            st.rerun()

        st.subheader("Ajouter un stage")

        with st.form("add_stage"):

            nom = st.text_input("Nom du stage")
            discipline = st.text_input("Discipline")
            date_stage = st.date_input("Date du stage")
            horaire = st.text_input("Horaires")
            niveau = st.text_input("Niveau minimum")

            places = st.number_input(
                "Nombre de places",
                min_value=1,
                value=8
            )

            tarif = st.number_input("Tarif (€)", min_value=0.0)

            ok = st.form_submit_button("Publier le stage")

            if ok:

                if nom.strip() and discipline.strip():

                    execute("""
                        INSERT INTO stages
                        (nom,discipline,date_stage,horaire,niveau,places,tarif)
                        VALUES (?,?,?,?,?,?,?)
                    """, (
                        nom,
                        discipline,
                        str(date_stage),
                        horaire,
                        niveau,
                        places,
                        tarif
                    ))

                    notify_all_families(
                        "Un nouveau stage est disponible : " + nom
                    )

                    st.success("Stage publié.")
                    st.rerun()

                else:
                    st.error("Indique le nom et la discipline.")

        st.divider()

        for stage in rows("SELECT * FROM stages ORDER BY date_stage"):

            with st.container(border=True):

                st.write(
                    f"**{stage['nom']}** — {stage['date_stage']}"
                )

                st.write(stage["discipline"], stage["horaire"])
                st.write("Places :", stage["places"])
                st.write("Tarif :", stage["tarif"], "€")

                if st.button(
                    "Supprimer ce stage",
                    key=f"del_stage_{stage['id']}"
                ):

                    execute(
                        "DELETE FROM stages WHERE id=?",
                        (stage["id"],)
                    )

                    st.rerun()

        st.divider()
        st.subheader("📋 Liste des inscriptions aux stages")

        inscriptions = rows("""
            SELECT registrations.id, registrations.paiement_statut,
                   children.prenom,
                   children.nom AS nom_cavalier,
                   families.nom AS famille,
                   stages.nom AS stage,
                   stages.date_stage
            FROM registrations
            JOIN children ON children.id = registrations.child_id
            LEFT JOIN families ON families.id = registrations.family_id
            JOIN stages ON stages.id = registrations.item_id
            WHERE registrations.type = 'stage'
            ORDER BY stages.date_stage, children.prenom
        """)

        if not inscriptions:
            st.info("Aucune inscription pour le moment.")

        for inscription in inscriptions:
            with st.container(border=True):
                st.write(
                    "**" + inscription["prenom"] + " " +
                    (inscription["nom_cavalier"] or "") + "**"
                )
                st.write("Famille :", inscription["famille"] or "Inconnue")
                st.write("Stage :", inscription["stage"])
                st.write("Date :", inscription["date_stage"])
                st.write("Paiement :", inscription.get("paiement_statut") or "À payer")
                statut_paiement = st.selectbox("Statut du paiement", ["À payer", "Payé", "En attente"], key=f"stage_payment_{inscription['id']}")
                if st.button("Enregistrer le statut", key=f"stage_payment_save_{inscription['id']}"):
                    execute("UPDATE registrations SET paiement_statut=? WHERE id=?", (statut_paiement, inscription["id"]))
                    st.rerun()
    # ---------------- CAVALIERS INSCRITS AUX STAGES ----------------

        st.divider()
        st.subheader("Cavaliers inscrits aux stages")

        inscriptions = rows("""
            SELECT
                registrations.id,
                children.prenom,
                children.nom AS nom_cavalier,
                families.nom AS famille,
                stages.nom AS stage,
                stages.date_stage
            FROM registrations
            JOIN children
                ON children.id = registrations.child_id
            LEFT JOIN families
                ON families.id = registrations.family_id
            JOIN stages
                ON stages.id = registrations.item_id
            WHERE registrations.type = 'stage'
            ORDER BY stages.date_stage, children.prenom
        """)

        if inscriptions:
            for inscription in inscriptions:
                with st.container(border=True):

                    st.write(
                        "**Stage :**",
                        inscription["stage"]
                    )

                    st.write(
                        "**Date :**",
                        inscription["date_stage"]
                    )

                    st.write(
                        "**Cavalier :**",
                        inscription["prenom"],
                        inscription["nom_cavalier"] or ""
                    )

                    st.write(
                        "**Famille :**",
                        inscription["famille"] or "Non renseignée"
                    )

        else:
            st.info("Aucune inscription pour le moment.")    
    # ---------------- EVENEMENTS ----------------

    @st.dialog("Événements", width="large")
    def _coach_section_7():
        if st.button("← Retour aux rubriques", key="coach_back_7"):
            st.session_state["coach_open_section"] = None
            st.rerun()

        st.subheader("Ajouter un concours ou événement")

        with st.form("add_event"):

            nom = st.text_input("Nom de l'événement")
            date_event = st.date_input("Date")
            description = st.text_area("Description")
            tarif = st.number_input("Tarif (€)", min_value=0.0)

            ok = st.form_submit_button("Publier l'événement")

            if ok:

                if nom.strip():

                    execute("""
                        INSERT INTO events
                        (nom,date_event,description,tarif)
                        VALUES (?,?,?,?)
                    """, (nom, str(date_event), description, tarif))

                    notify_all_families(
                        "Nouvel événement : " + nom
                    )

                    st.success("Événement publié.")
                    st.rerun()

        st.divider()

        for event in rows("SELECT * FROM events ORDER BY date_event"):

            with st.container(border=True):

                st.write(
                    f"**{event['nom']}** — {event['date_event']}"
                )

                st.write(event["description"])

                if st.button(
                    "Supprimer",
                    key=f"del_event_{event['id']}"
                ):

                    execute(
                        "DELETE FROM events WHERE id=?",
                        (event["id"],)
                    )

                    st.rerun()

    # ---------------- ACTUALITES ----------------

    @st.dialog("Actualités", width="large")
    def _coach_section_8():
        if st.button("← Retour aux rubriques", key="coach_back_8"):
            st.session_state["coach_open_section"] = None
            st.rerun()

        st.subheader("Rédiger un article")

        with st.form("add_post"):

            titre = st.text_input("Titre de l'article")
            contenu = st.text_area("Texte de l'article")
            photo = st.text_input("Lien de la photo (facultatif)")

            ok = st.form_submit_button("Publier l'article")

            if ok:

                if titre.strip() and contenu.strip():

                    execute("""
                        INSERT INTO posts
                        (titre,contenu,photo,date_post)
                        VALUES (?,?,?,?)
                    """, (
                        titre,
                        contenu,
                        photo,
                        date.today().strftime("%d/%m/%Y")
                    ))

                    notify_all_families(
                        "Nouvelle actualité : " + titre
                    )

                    st.success("Article publié.")
                    st.rerun()

        st.divider()

        for post in rows("SELECT * FROM posts ORDER BY id DESC"):

            with st.container(border=True):

                st.write("**" + post["titre"] + "**")
                st.write(post["contenu"])

                if post["photo"]:
                    st.image(post["photo"], width=200)

                if st.button(
                    "Supprimer l'article",
                    key=f"del_post_{post['id']}"
                ):

                    execute(
                        "DELETE FROM posts WHERE id=?",
                        (post["id"],)
                    )

                    st.rerun()

    # ---------------- BALADES ----------------

    @st.dialog("Balades", width="large")
    def _coach_section_9():
        if st.button("← Retour aux rubriques", key="coach_back_9"):
            st.session_state["coach_open_section"] = None
            st.rerun()

        st.subheader("Demandes de balades")

        for ride in rows("SELECT * FROM rides ORDER BY id DESC"):

            with st.container(border=True):

                st.write("Responsable :", ride["nom_responsable"])
                st.write("Enfant :", ride["prenom_enfant"])
                st.write("Téléphone :", ride["telephone"])
                st.write("Mail :", ride["email"])

                st.write(
                    ride["date_balade"],
                    "à",
                    ride["horaire"]
                )

                st.write("Tarif :", ride["tarif"], "€")
                st.write("Statut :", ride["statut"])

                if ride["statut"] == "En attente":

                    a, b = st.columns(2)

                    if a.button(
                        "Confirmer",
                        key=f"ride_yes_{ride['id']}"
                    ):

                        execute(
                            "UPDATE rides SET statut='Confirmée' WHERE id=?",
                            (ride["id"],)
                        )

                        st.rerun()

                    if b.button(
                        "Refuser",
                        key=f"ride_no_{ride['id']}"
                    ):

                        execute(
                            "UPDATE rides SET statut='Refusée' WHERE id=?",
                            (ride["id"],)
                        )

                        st.rerun()

    
    # ---------------- ATTRIBUTIONS SEMAINE ----------------

    @st.dialog("Attributions semaine", width="large")
    def _coach_section_10():
        if st.button("← Retour aux rubriques", key="coach_back_10"):
            st.session_state["coach_open_section"] = None
            st.rerun()
        st.info("Utilise la rubrique « Attributions du jour + PDF » pour choisir une date, attribuer les montures et générer le planning PDF.")

    @st.dialog("Gestion des équidés", width="large")
    def _coach_section_11():
        if st.button("← Retour aux rubriques", key="coach_back_11"):
            st.session_state["coach_open_section"] = None
            st.rerun()
        st.subheader("Gestion des chevaux et poneys")

        equides = rows("SELECT * FROM ponies ORDER BY nom")

        if not equides:
            st.info("Aucun équidé enregistré.")

        for equide in equides:
            with st.container(border=True):

                st.write("### " + equide["nom"])

                if equide["photo"]:
                    st.image(equide["photo"], width=150)

                st.write("Âge :", equide["age"], "ans")
                st.write("Description :", equide["description"])

                if st.button(
                    "Supprimer " + equide["nom"],
                    key=f"delete_equide_{equide['id']}"
                ):
                    # Supprimer ses anciennes attributions
                    execute(
                        "DELETE FROM assignments WHERE pony_id=?",
                        (equide["id"],)
                    )

                    execute(
                        "DELETE FROM pony_assignments WHERE pony_id=?",
                        (equide["id"],)
                    )
                    execute("DELETE FROM daily_assignments WHERE pony_id=?", (equide["id"],))
                    execute("DELETE FROM equid_weekly_limits WHERE pony_id=?", (equide["id"],))

                    # Supprimer l'équidé
                    execute(
                        "DELETE FROM ponies WHERE id=?",
                        (equide["id"],)
                    )

                    st.success("Équidé supprimé.")
                    st.rerun()
                    
    
    
    # ---------------- HEURES DES EQUIDES ----------------

    @st.dialog("Limites d'heures", width="large")
    def _coach_section_12():
        if st.button("← Retour aux rubriques", key="coach_back_12"):
            st.session_state["coach_open_section"] = None
            st.rerun()
        st.subheader("Définir la limite hebdomadaire de chaque équidé")
        for equide_limit in rows("SELECT id,nom FROM ponies WHERE actif=1 ORDER BY nom"):
            current_limit = equid_weekly_limit(equide_limit["id"])
            col1, col2 = st.columns([2,1])
            col1.write("**" + equide_limit["nom"] + "**")
            new_limit = col2.number_input("Maximum (heures / semaine)", min_value=0.5, max_value=60.0, value=current_limit/60, step=0.5, key=f"limit_hours_{equide_limit['id']}")
            if st.button("Enregistrer la limite", key=f"save_limit_{equide_limit['id']}"):
                execute("INSERT INTO equid_weekly_limits (pony_id,max_minutes) VALUES (?,?) ON CONFLICT (pony_id) DO UPDATE SET max_minutes=EXCLUDED.max_minutes", (equide_limit["id"], int(new_limit*60)))
                st.success("Limite enregistrée pour " + equide_limit["nom"] + ".")
                st.rerun()
        st.divider()
        st.header("Heures hebdomadaires des équidés")

        heures = rows("""
            SELECT p.id AS pony_id, p.nom AS equide,
                   COUNT(a.id) AS nombre_cours,
                   COALESCE(SUM(COALESCE(l.duree, 0)), 0) AS minutes
            FROM ponies p
            LEFT JOIN assignments a ON a.pony_id = p.id
            LEFT JOIN lessons l ON l.id = a.lesson_id
            WHERE COALESCE(p.actif, 1)=1
            GROUP BY p.id, p.nom
            ORDER BY p.nom
        """)

        if heures:
            st.subheader("Récapitulatif par poney")

            total = sum(h["minutes"] or 0 for h in heures)

            st.metric(
                "Total des heures hebdomadaires",
                f"{total / 60:.2f} h"
            )

            for h in heures:
                minutes = h["minutes"] or 0
                limite = equid_weekly_limit(h["pony_id"])
                st.write(
                    f"**{h['equide']}** : "
                    f"{minutes / 60:.2f} h — "
                    f"{h['nombre_cours']} cours — limite : {limite/60:.1f} h — "
                    f"reste : {max(0, limite-minutes)/60:.1f} h"
                )
                if minutes > limite:
                    st.warning(f"{h['equide']} dépasse actuellement sa limite hebdomadaire. Les nouvelles attributions sont bloquées jusqu'à ajustement de la répartition ou de la limite.")

            import io
            from reportlab.lib import colors
            from reportlab.lib.pagesizes import A4, landscape
            from reportlab.lib.styles import getSampleStyleSheet
            from reportlab.platypus import (
                SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
            )

            fichier = io.BytesIO()

            document = SimpleDocTemplate(
                fichier,
                pagesize=landscape(A4)
            )

            styles = getSampleStyleSheet()

            contenu = [
                Paragraph("AC EQUITATION", styles["Title"]),
                Paragraph("Heures hebdomadaires des poneys", styles["Heading2"]),
                Spacer(1, 20)
            ]

            donnees = [
                ["Poney / Cheval", "Nombre de cours", "Heures"]
            ]

            for h in heures:
                donnees.append([
                    h["equide"],
                    h["nombre_cours"],
                    round((h["minutes"] or 0) / 60, 2)
                ])

            tableau = Table(donnees)

            tableau.setStyle(TableStyle([
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1768AC")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                ("PADDING", (0, 0), (-1, -1), 10),
                ("ALIGN", (1, 1), (-1, -1), "CENTER")
            ]))

            contenu.append(tableau)
            document.build(contenu)

            st.download_button(
                "📄 Télécharger le PDF des heures",
                data=fichier.getvalue(),
                file_name="heures_hebdomadaires_AC_Equitation.pdf",
                mime="application/pdf"
            )

        else:
            st.info(
                "Aucune attribution de poney enregistrée."
            )
            
    
    # ---------------- PENSIONS COMPLETES ----------------

    @st.dialog("Pensions complètes", width="large")
    def _coach_section_13():
        if st.button("← Retour aux rubriques", key="coach_back_13"):
            st.session_state["coach_open_section"] = None
            st.rerun()
        st.header("🐴 Gestion des pensions complètes")

        enfants = rows(
            "SELECT id, prenom, nom FROM children ORDER BY prenom"
        )
        equides = rows(
            "SELECT id, nom FROM ponies WHERE actif=1 ORDER BY nom"
        )

        st.subheader("Créer un contrat")

        if enfants and equides:
            enfant_options = {
                f"{e['prenom']} {e['nom'] or ''} (ID {e['id']})": e["id"]
                for e in enfants
            }
            equide_options = {
                e["nom"]: e["id"] for e in equides
            }

            with st.form("creer_pension_complete"):
                enfant = st.selectbox(
                    "Cavalier",
                    list(enfant_options.keys())
                )
                equide = st.selectbox(
                    "Cheval ou poney",
                    list(equide_options.keys())
                )
                debut = st.date_input("Date de début")
                fin = st.date_input("Date de fin")
                tarif = st.number_input(
                    "Tarif (€)",
                    min_value=0.0,
                    step=10.0
                )

                enregistrer = st.form_submit_button(
                    "Créer le contrat"
                )

                if enregistrer:
                    if fin < debut:
                        st.error("La date de fin doit être après le début.")
                    else:
                        execute(
                            """INSERT INTO full_boarding
                            (pony_id, child_id, date_debut, date_fin, tarif)
                            VALUES (?, ?, ?, ?, ?)""",
                            (
                                equide_options[equide],
                                enfant_options[enfant],
                                str(debut),
                                str(fin),
                                tarif
                            )
                        )
                        st.success("Contrat créé !")
                        st.rerun()
        else:
            st.warning(
                "Ajoute d'abord au moins un cavalier et un équidé."
            )

        st.divider()
        st.subheader("Contrats enregistrés")

        contrats = rows("""
            SELECT full_boarding.*, ponies.nom AS equide,
                   children.prenom, children.nom AS nom_cavalier
            FROM full_boarding
            JOIN ponies ON ponies.id = full_boarding.pony_id
            JOIN children ON children.id = full_boarding.child_id
            ORDER BY full_boarding.date_debut DESC
        """)

        if not contrats:
            st.info("Aucun contrat enregistré.")

        for contrat in contrats:
            with st.container(border=True):
                st.write(
                    f"**{contrat['equide']} — "
                    f"{contrat['prenom']} {contrat['nom_cavalier'] or ''}**"
                )
                st.write("Du :", contrat["date_debut"])
                st.write("Au :", contrat["date_fin"])
                st.write("Tarif :", contrat["tarif"], "€")
                st.write("Statut :", contrat["statut"])

                if contrat["statut"] == "Active":
                    if st.button(
                        "Terminer le contrat",
                        key=f"fin_pension_{contrat['id']}"
                    ):
                        execute(
                            "UPDATE full_boarding SET statut='Terminée' WHERE id=?",
                            (contrat["id"],)
                        )
                        st.rerun()
    # =========================================================
    # GESTION DES PALEFRENIERS
    # =========================================================

    @st.dialog("Palefreniers", width="large")
    def _coach_section_14():
        if st.button("← Retour aux rubriques", key="coach_back_14"):
            st.session_state["coach_open_section"] = None
            st.rerun()
        st.header("🐴 Gestion des palefreniers")

        st.subheader("Créer un compte")

        with st.form("creation_palefrenier"):
            nom = st.text_input("Nom et prénom")
            username = st.text_input("Identifiant")
            password = st.text_input("Mot de passe", type="password")

            creer = st.form_submit_button("Créer le compte")

            if creer:
                if not nom or not username or not password:
                    st.error("Remplis tous les champs.")
                else:
                    try:
                        execute(
                            """INSERT INTO stable_staff
                            (nom, username, password, actif)
                            VALUES (?, ?, ?, 1)""",
                            (
                                nom.strip(),
                                username.strip(),
                                hash_password(password)
                            )
                        )
                        st.success("Compte créé avec succès !")
                        st.rerun()
                    except Exception:
                        st.error("Cet identifiant est déjà utilisé.")

        st.divider()
        st.subheader("Comptes existants")

        staff_list = rows(
            "SELECT * FROM stable_staff ORDER BY nom"
        )

        for staff in staff_list:
            st.write(
                "🐴 " + staff["nom"] +
                " — Identifiant : " + staff["username"]
            )
    # =========================================================
    # SAUVEGARDES ET RESTAURATION
    # =========================================================

    @st.dialog("Sauvegardes", width="large")
    def _coach_section_15():
        if st.button("← Retour aux rubriques", key="coach_back_15"):
            st.session_state["coach_open_section"] = None
            st.rerun()
        st.header("💾 Sauvegardes AC Équitation")
        st.write(
            "Les modifications sont enregistrées directement dans Supabase. "
            "Tu peux aussi télécharger une copie de sécurité sur ton ordinateur."
        )

        st.subheader("Télécharger une sauvegarde complète")
        st.warning(
            "Le fichier contient les données du club ainsi que les identifiants "
            "et les mots de passe sous forme hachée. Garde-le privé."
        )

        try:
            fichier_sauvegarde = create_backup_json()
            st.download_button(
                "⬇️ Télécharger toute la sauvegarde",
                data=fichier_sauvegarde,
                file_name=f"AC_Equitation_sauvegarde_{date.today().isoformat()}.json",
                mime="application/json",
                key="download_full_backup"
            )
        except Exception:
            st.error("Impossible de créer la sauvegarde pour le moment.")

        st.divider()
        st.subheader("Restaurer une sauvegarde")
        fichier_a_restaurer = st.file_uploader(
            "Choisir un fichier de sauvegarde AC Équitation (.json)",
            type=["json"],
            key="restore_backup_file"
        )

        if fichier_a_restaurer is not None:
            try:
                apercu = json.loads(
                    fichier_a_restaurer.getvalue().decode("utf-8")
                )
                if apercu.get("format") != "AC_EQUITATION_BACKUP_V1":
                    st.error("Ce fichier n'est pas une sauvegarde AC Équitation.")
                else:
                    nombre = sum(
                        len(valeurs)
                        for valeurs in apercu.get("tables", {}).values()
                        if isinstance(valeurs, list)
                    )
                    st.info(
                        f"Sauvegarde du {apercu.get('created_at', 'date inconnue')} "
                        f"— {nombre} enregistrements trouvés."
                    )
                    st.caption(
                        "La restauration ajoute les données manquantes sans "
                        "supprimer ni remplacer les données déjà présentes."
                    )
                    if st.button(
                        "Restaurer cette sauvegarde",
                        key="confirm_restore_backup"
                    ):
                        restore_backup_json(fichier_a_restaurer.getvalue())
                        st.success("Sauvegarde restaurée.")
                        st.rerun()
            except Exception:
                st.error("Le fichier est illisible ou la sauvegarde est endommagée.")


# =========================================================
# CREATION DES COMPTES COACHS
# =========================================================
    @st.dialog("Paiements", width="large")
    def _coach_section_16():
        if st.button("← Retour aux rubriques", key="coach_back_16"):
            st.session_state["coach_open_section"] = None
            st.rerun()
        st.subheader("Créer et suivre les paiements")
        children_pay = rows("SELECT id, prenom, nom FROM children ORDER BY prenom")
        if children_pay:
            child_map = {f"{c['prenom']} {c['nom'] or ''} (#{c['id']})": c["id"] for c in children_pay}
            with st.form("create_payment_record"):
                who = st.selectbox("Cavalier", list(child_map.keys()))
                kind = st.selectbox("Type", ["Cours", "Stage", "Autre"])
                label = st.text_input("Libellé", placeholder="Ex. Forfait cours de novembre")
                amount = st.number_input("Montant (€)", min_value=0.0, step=5.0)
                due = st.date_input("Date limite", value=date.today())
                create = st.form_submit_button("Créer le paiement")
            if create:
                if not label.strip():
                    st.error("Ajoute un libellé.")
                else:
                    execute("INSERT INTO payments (child_id,type,label,amount,statut,date_echeance,created_at) VALUES (?,?,?,?,?,?,?)", (child_map[who], kind, label.strip(), amount, "À payer", due.isoformat(), datetime.now().isoformat()))
                    st.success("Paiement ajouté.")
                    st.rerun()
        st.divider()
        for pay in rows("SELECT payments.*, children.prenom, children.nom AS nom_cavalier FROM payments JOIN children ON children.id=payments.child_id ORDER BY payments.id DESC"):
            with st.container(border=True):
                st.write(f"**{pay['prenom']} {pay['nom_cavalier'] or ''}** — {pay['label']} — {float(pay['amount'] or 0):.2f} €")
                st.write("Statut :", pay["statut"], " | Échéance :", pay["date_echeance"] or "Non définie")
                new_status = st.selectbox("Statut du règlement", ["À payer", "Payé", "En attente", "Annulé"], index=["À payer", "Payé", "En attente", "Annulé"].index(pay["statut"] if pay["statut"] in ["À payer", "Payé", "En attente", "Annulé"] else "À payer"), key=f"pay_status_{pay['id']}")
                if st.button("Enregistrer le statut", key=f"save_pay_{pay['id']}"):
                    execute("UPDATE payments SET statut=? WHERE id=?", (new_status, pay["id"]))
                    st.rerun()

    @st.dialog("Sondages", width="large")
    def _coach_section_17():
        if st.button("← Retour aux rubriques", key="coach_back_17"):
            st.session_state["coach_open_section"] = None
            st.rerun()
        st.subheader("Créer un sondage")
        with st.form("create_poll"):
            question = st.text_input("Question du sondage")
            options_text = st.text_area("Réponses possibles (une par ligne)", placeholder="Oui\nNon\nJe ne sais pas")
            publish = st.form_submit_button("Publier le sondage")
        if publish:
            options = [x.strip() for x in options_text.splitlines() if x.strip()]
            if not question.strip() or len(options) < 2:
                st.error("Il faut une question et au moins deux réponses.")
            else:
                poll_id = insert_id("INSERT INTO polls (question,active,created_at) VALUES (?,1,?) RETURNING id", (question.strip(), datetime.now().isoformat()))
                for option in options:
                    execute("INSERT INTO poll_options (poll_id,option_text) VALUES (?,?)", (poll_id, option))
                st.success("Sondage publié.")
                st.rerun()
        st.divider()
        st.subheader("Sondages et résultats")
        for poll in rows("SELECT * FROM polls ORDER BY id DESC"):
            with st.container(border=True):
                st.write("**" + poll["question"] + "**")
                options = rows("SELECT * FROM poll_options WHERE poll_id=? ORDER BY id", (poll["id"],))
                for option in options:
                    count = one("SELECT COUNT(*) AS n FROM poll_votes WHERE poll_id=? AND option_id=?", (poll["id"], option["id"]))["n"]
                    st.write(f"{option['option_text']} : {count} réponse(s)")
                if st.button("Clôturer / rouvrir", key=f"toggle_poll_{poll['id']}"):
                    execute("UPDATE polls SET active=? WHERE id=?", (0 if poll["active"] else 1, poll["id"]))
                    st.rerun()
                votes = rows("SELECT children.prenom, children.nom, poll_options.option_text FROM poll_votes JOIN children ON children.id=poll_votes.child_id JOIN poll_options ON poll_options.id=poll_votes.option_id WHERE poll_votes.poll_id=? ORDER BY children.prenom", (poll["id"],))
                if votes:
                    st.caption("Réponses enregistrées :")
                    for vote in votes:
                        st.write(f"{vote['prenom']} {vote['nom'] or ''} — {vote['option_text']}")

    @st.dialog("Comptes élèves", width="large")
    def _coach_section_18():
        if st.button("← Retour aux rubriques", key="coach_back_18"):
            st.session_state["coach_open_section"] = None
            st.rerun()
        st.subheader("Créer les codes d'accès des élèves")
        st.info("L'élève se connectera avec son prénom + nom, son cours habituel et le code individuel fourni par le coach.")
        pupils = rows("SELECT DISTINCT ON (c.id) c.id,c.prenom,c.nom,l.jour,l.heure,l.niveau FROM children c LEFT JOIN assignments a ON a.child_id=c.id LEFT JOIN lessons l ON l.id=a.lesson_id ORDER BY c.id, a.id DESC")
        for pupil in pupils:
            with st.container(border=True):
                st.write(f"**{pupil['prenom']} {pupil['nom'] or ''}** — {pupil['jour'] or 'Cours non défini'} {pupil['heure'] or ''} {pupil['niveau'] or ''}")
                existing = one("SELECT child_id FROM student_accounts WHERE child_id=?", (pupil["id"],))
                button_label = "Réinitialiser le code élève" if existing else "Créer un code élève"
                if st.button(button_label, key=f"make_pin_{pupil['id']}"):
                    pin = str(secrets.randbelow(900000) + 100000)
                    execute("INSERT INTO student_accounts (child_id,pin_hash) VALUES (?,?) ON CONFLICT (child_id) DO UPDATE SET pin_hash=EXCLUDED.pin_hash", (pupil["id"], hash_password(pin)))
                    st.session_state[f"new_pin_{pupil['id']}"] = pin
                    st.rerun()
                if st.session_state.get(f"new_pin_{pupil['id']}"):
                    st.success("Code à transmettre à l'élève : " + st.session_state[f"new_pin_{pupil['id']}"])
                elif existing:
                    st.caption("Un code existe déjà. Tu peux le réinitialiser si l'élève l'a perdu.")

    @st.dialog("Attributions du jour + PDF", width="large")
    def _coach_daily_assignments():
        if st.button("← Retour aux rubriques", key="coach_back_daily"):
            st.session_state["coach_open_section"] = None
            st.rerun()
        st.subheader("Attributions des cavaliers pour une date")
        selected_date = st.date_input("Choisir la date", value=date.today(), key="daily_assign_date")
        jours_fr = ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"]
        jour = jours_fr[selected_date.weekday()]
        daily_lessons = rows("SELECT * FROM lessons WHERE jour=? ORDER BY heure", (jour,))
        st.caption(f"Cours du {jour} {selected_date.strftime('%d/%m/%Y')}")
        if not daily_lessons:
            st.info("Aucun cours prévu ce jour-là.")
        for lesson in daily_lessons:
            st.markdown(f"### {lesson['heure']} — {lesson['niveau']} ({lesson['duree']} min)")
            pupils = rows("""SELECT c.id,c.prenom,c.nom,a.pony_id FROM assignments a JOIN children c ON c.id=a.child_id WHERE a.lesson_id=? ORDER BY c.prenom""", (lesson["id"],))
            if not pupils:
                st.info("Aucun cavalier inscrit à ce cours.")
                continue
            equides = rows("SELECT id,nom FROM ponies WHERE actif=1 ORDER BY nom")
            if not equides:
                st.warning("Ajoute d'abord des poneys ou chevaux.")
                continue
            pony_map = {e["nom"]: e["id"] for e in equides}
            with st.form(f"daily_form_{selected_date}_{lesson['id']}"):
                selections = {}
                st.write("Coche **Absent** si le cavalier ne vient pas à ce cours ce jour-là.")
                st.write("| Cavalier | Absent | Poney / cheval |")
                for pupil in pupils:
                    current = one("SELECT pony_id FROM daily_assignments WHERE date_cours=? AND lesson_id=? AND child_id=?", (selected_date.isoformat(), lesson["id"], pupil["id"]))
                    current_id = current["pony_id"] if current else pupil["pony_id"]
                    absence = one("SELECT id FROM daily_lesson_absences WHERE date_cours=? AND lesson_id=? AND child_id=?", (selected_date.isoformat(), lesson["id"], pupil["id"]))
                    is_absent = bool(absence)
                    labels = ["À attribuer"] + list(pony_map.keys())
                    default_label = next((name for name, pid in pony_map.items() if pid == current_id), "À attribuer")
                    col_rider, col_absent, col_mount = st.columns([2, 1, 2])
                    col_rider.write(f"**{pupil['prenom']} {pupil['nom'] or ''}**")
                    absent_choice = col_absent.checkbox("Absent", value=is_absent, key=f"daily_absent_{selected_date}_{lesson['id']}_{pupil['id']}")
                    choice = col_mount.selectbox("Poney / cheval", labels, index=labels.index(default_label), key=f"daily_{selected_date}_{lesson['id']}_{pupil['id']}", label_visibility="collapsed", disabled=absent_choice)
                    selections[pupil["id"]] = (choice, current_id, absent_choice)
                save = st.form_submit_button("Enregistrer les attributions et les absences")
            if save:
                errors = []
                projected = {}
                for equide in equides:
                    projected[equide["id"]] = equid_weekly_minutes(equide["id"])
                # Remplace la monture habituelle par celle du jour; une absence
                # retire le cours de la charge prévue pour l'équidé.
                for child_id, (choice, previous_id, absent_choice) in selections.items():
                    current_regular = one("SELECT pony_id FROM assignments WHERE child_id=? AND lesson_id=? ORDER BY id DESC LIMIT 1", (child_id, lesson["id"]))
                    if current_regular and current_regular["pony_id"]:
                        projected[current_regular["pony_id"]] = projected.get(current_regular["pony_id"], 0) - int(lesson["duree"] or 0)
                    if absent_choice or choice == "À attribuer":
                        continue
                    pony_id = pony_map[choice]
                    projected[pony_id] = projected.get(pony_id, 0) + int(lesson["duree"] or 0)
                for equide in equides:
                    used = projected.get(equide["id"], 0)
                    limit = equid_weekly_limit(equide["id"])
                    if used > limit:
                        errors.append(f"{equide['nom']} : limite de {limit/60:.1f} h dépassée ({used/60:.1f} h prévues).")
                if errors:
                    for error in errors: st.error(error)
                else:
                    for child_id, (choice, previous_id, absent_choice) in selections.items():
                        if absent_choice:
                            execute("INSERT INTO daily_lesson_absences (date_cours,lesson_id,child_id,created_at) VALUES (?,?,?,?) ON CONFLICT (date_cours,lesson_id,child_id) DO UPDATE SET created_at=EXCLUDED.created_at", (selected_date.isoformat(), lesson["id"], child_id, datetime.now().isoformat()))
                        else:
                            execute("DELETE FROM daily_lesson_absences WHERE date_cours=? AND lesson_id=? AND child_id=?", (selected_date.isoformat(), lesson["id"], child_id))
                        if choice == "À attribuer":
                            execute("DELETE FROM daily_assignments WHERE date_cours=? AND lesson_id=? AND child_id=?", (selected_date.isoformat(), lesson["id"], child_id))
                        else:
                            execute("""INSERT INTO daily_assignments (date_cours,lesson_id,child_id,pony_id) VALUES (?,?,?,?) ON CONFLICT (date_cours,lesson_id,child_id) DO UPDATE SET pony_id=EXCLUDED.pony_id""", (selected_date.isoformat(), lesson["id"], child_id, pony_map[choice]))
                    st.success("Attributions et absences enregistrées pour cette date.")
                    st.rerun()
        st.divider()
        st.subheader("Générer le planning PDF de la journée")
        import io
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
        buffer = io.BytesIO()
        doc = SimpleDocTemplate(buffer, pagesize=A4, title="Planning AC Equitation")
        styles = getSampleStyleSheet()
        story = [Paragraph("AC ÉQUITATION — Planning des cours", styles["Title"]), Paragraph(selected_date.strftime("%d/%m/%Y"), styles["Heading2"]), Spacer(1, 12)]
        for lesson in daily_lessons:
            story.append(Paragraph(f"{lesson['heure']} — {lesson['niveau']}", styles["Heading3"]))
            data = [["Prénom du cavalier", "Poney / cheval"]]
            pupils = rows("""SELECT c.id,c.prenom,a.pony_id FROM assignments a JOIN children c ON c.id=a.child_id WHERE a.lesson_id=? ORDER BY c.prenom""", (lesson["id"],))
            for pupil in pupils:
                absent = one("SELECT id FROM daily_lesson_absences WHERE date_cours=? AND lesson_id=? AND child_id=?", (selected_date.isoformat(), lesson["id"], pupil["id"]))
                if absent:
                    data.append([pupil["prenom"] + " — ABSENT", "—"])
                    continue
                daily = one("SELECT pony_id FROM daily_assignments WHERE date_cours=? AND lesson_id=? AND child_id=?", (selected_date.isoformat(), lesson["id"], pupil["id"]))
                pony_id = daily["pony_id"] if daily else pupil["pony_id"]
                pony = one("SELECT nom FROM ponies WHERE id=?", (pony_id,)) if pony_id else None
                data.append([pupil["prenom"], pony["nom"] if pony else "À définir"])
            if len(data) == 1: data.append(["Aucun cavalier inscrit", "—"])
            table = Table(data, colWidths=[220, 220], repeatRows=1)
            table.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#1768AC")),("TEXTCOLOR",(0,0),(-1,0),colors.white),("GRID",(0,0),(-1,-1),0.5,colors.grey),("PADDING",(0,0),(-1,-1),7)]))
            story.extend([table, Spacer(1, 10)])
        doc.build(story)
        st.download_button("📄 Télécharger le planning PDF", buffer.getvalue(), file_name=f"planning_AC_Equitation_{selected_date.isoformat()}.pdf", mime="application/pdf", key="download_daily_planning_pdf")

    # ---------------- COURS PERSONNELS DU COACH ----------------
    @st.dialog("Mes cours personnels", width="large")
    def _coach_personal_courses():
        if st.button("← Retour aux rubriques", key="coach_back_personal_courses"):
            st.session_state["coach_open_section"] = None
            st.rerun()

        coach_id = int(st.session_state.user_id)
        st.subheader("Créer et enregistrer un cours")
        with st.form("coach_personal_course_form"):
            title = st.text_input("Titre du cours", placeholder="Ex. Parcours de précision")
            discipline = st.selectbox("Discipline", ["Obstacle", "Dressage", "Équifun", "Jeux à poney", "Travail à pied", "Mise en selle", "Voltige", "Balade", "Plat", "Autre"])
            galop = st.selectbox("Galop visé", ["Débutant", "Galop 1", "Galop 2", "Galop 3", "Galop 4", "Galop 5", "Galop 6", "Galop 7", "Niveaux mélangés"])
            niveau = st.selectbox("Niveau réel du groupe", ["Débutants", "En progression", "Confirmés", "Niveaux mélangés"])
            nb = st.number_input("Nombre de cavaliers", min_value=1, max_value=20, value=6)
            duree = st.number_input("Durée (minutes)", min_value=10, max_value=120, value=45, step=5)
            contenu = st.text_area("Contenu / déroulement", height=220, placeholder="Objectifs, matériel, installation, consignes, déroulement, variantes et sécurité…")
            save_course = st.form_submit_button("💾 Enregistrer mon cours", use_container_width=True)
        if save_course:
            if not title.strip() or not contenu.strip():
                st.error("Ajoute au minimum un titre et le contenu du cours.")
            else:
                execute("""INSERT INTO coach_personal_courses
                    (coach_id,title,discipline,galop,niveau,nb_cavaliers,duree,contenu)
                    VALUES (?,?,?,?,?,?,?,?)""",
                    (coach_id,title.strip(),discipline,galop,niveau,int(nb),int(duree),contenu.strip()))
                st.success("Cours enregistré dans tes cours personnels !")
                st.rerun()

        st.divider()
        st.subheader("Mes cours enregistrés")
        saved = rows("SELECT * FROM coach_personal_courses WHERE coach_id=? ORDER BY created_at DESC", (coach_id,))
        if not saved:
            st.info("Tu n’as pas encore enregistré de cours.")
        for course in saved:
            with st.expander(f"{course['title']} — {course['discipline']} · {course['galop']}"):
                st.caption(f"{course['nb_cavaliers']} cavaliers · {course['duree']} min · {course['niveau']}")
                st.text_area("Contenu", value=course["contenu"], height=180, key=f"personal_course_content_{course['id']}")
                if st.button("Supprimer ce cours", key=f"delete_personal_course_{course['id']}"):
                    execute("DELETE FROM coach_personal_courses WHERE id=? AND coach_id=?", (course["id"],coach_id))
                    st.success("Cours supprimé.")
                    st.rerun()

    # ---------------- GENERATEUR GRATUIT D'EXERCICES ----------------
    @st.dialog("Générateur gratuit d’exercices", width="large")
    def _coach_ai_exercise():
        if st.button("← Retour aux rubriques", key="coach_back_ai_exercise"):
            st.session_state["coach_open_section"] = None
            st.rerun()

        st.write("Génère un exercice directement dans AC Équitation, sans clé API ni crédits. Tu peux ensuite le modifier et l’enregistrer.")
        with st.form("coach_ai_exercise_form"):
            galop = st.selectbox("Galop demandé", ["Débutant", "Galop 1", "Galop 2", "Galop 3", "Galop 4", "Galop 5", "Galop 6", "Galop 7", "Niveaux mélangés"])
            discipline = st.selectbox("Discipline", ["Obstacle", "Dressage", "Équifun", "Jeux à poney", "Travail à pied", "Mise en selle", "Voltige", "Balade", "Plat", "Autre"])
            niveau = st.selectbox("Niveau des cavaliers", ["Débutants", "En progression", "Confirmés", "Niveaux mélangés"])
            nb = st.number_input("Nombre de cavaliers", min_value=1, max_value=20, value=6)
            duree = st.number_input("Durée souhaitée (minutes)", min_value=10, max_value=120, value=45, step=5)
            contraintes = st.text_area("Contraintes / matériel disponible (facultatif)", placeholder="Ex. carrière 20×40 m, 6 plots, pas de barres…")
            generate = st.form_submit_button("✨ Générer l’exercice gratuitement", use_container_width=True)

        if generate:
            # Bibliothèque locale : aucune requête Internet ni clé API.
            exercise_library = {
                "Obstacle": [
                    ("Le parcours des lignes", "6 à 8 plots et 3 à 5 barres au sol", "Installe une ligne de plots pour matérialiser le départ, puis trois dispositifs simples : barres au sol espacées, passage entre deux plots et grande courbe. Pour les niveaux adaptés, les barres peuvent être relevées très bas sous la supervision du coach.", "Les cavaliers réalisent d’abord chaque dispositif séparément au pas, puis enchaînent à l’allure adaptée. Le coach observe la régularité, la direction et la préparation avant chaque dispositif. Faire passer les cavaliers un par un avec une distance suffisante.", "Réduire le nombre de dispositifs et rester au pas. | Ajouter une transition ou une courbe plus précise, sans augmenter la hauteur."),
                    ("Les barres de rythme", "4 à 6 barres au sol et des plots", "Prépare une ligne droite avec des barres au sol adaptées à la taille des poneys/chevaux, puis une grande boucle de retour. Le coach vérifie l’espacement avant le passage.", "Les cavaliers abordent la ligne dans une allure régulière, regardent loin et gardent une trajectoire droite. Ils repassent ensuite en décrivant la boucle. Ne pas chercher à accélérer pour franchir les barres.", "Passer une seule barre au sol. | Ajouter une seconde ligne ou demander une transition avant/après."),
                    ("Le petit parcours précis", "4 plots et 2 barres au sol", "Installe un parcours avec une ligne droite, une courbe large, un passage entre deux plots et deux barres au sol. Laisse un espace de sécurité entre les ateliers.", "Chaque cavalier effectue le parcours à son rythme. Le coach donne un objectif unique à chaque passage : regarder la sortie, garder une allure constante ou préparer la courbe. Alterner les sens seulement si la piste est libre.", "Élargir les courbes et retirer les barres. | Ajouter un changement de direction plus précis ou une transition."),
                ],
                "Dressage": [
                    ("Les figures dans les lettres", "Plots ou lettres de manège", "Repère les lettres principales et prépare un grand cercle, une diagonale et une ligne droite. Garde des trajectoires assez larges pour le niveau du groupe.", "Les cavaliers réalisent une figure à la fois, puis les enchaînent. Le coach demande de regarder vers la sortie de la figure, de préparer le changement de direction et de conserver une allure régulière.", "Faire les figures au pas avec un tracé simplifié. | Enchaîner deux figures avec une transition précise."),
                    ("Transitions aux repères", "Lettres du manège ou 4 plots", "Choisis quatre repères faciles à voir autour de la carrière. Définis une transition simple à chaque repère, adaptée au niveau.", "Les cavaliers préparent la transition avant d’arriver au repère, puis vérifient que l’allure reste stable. Espacer les demandes et laisser le temps de récupérer.", "Faire uniquement pas-arrêt-pas. | Ajouter des transitions trot-pas ou des variations d’amplitude selon le niveau."),
                    ("Le cercle régulier", "2 à 4 plots", "Place deux plots pour visualiser le diamètre d’un grand cercle. Le coach choisit un cercle adapté à l’espace et au niveau du cheval.", "Les cavaliers suivent le cercle en regardant leur trajectoire, sans tirer sur les rênes. Le coach observe la régularité du tracé et l’équilibre, puis change de main après une pause.", "Tracer un grand cercle au pas. | Enchaîner cercle et ligne droite avec une transition."),
                ],
                "Équifun": [
                    ("Les 4 ateliers", "Plots, cerceaux, barres au sol, objet léger", "Crée quatre ateliers : slalom large, passage entre plots, barre au sol et dépôt d’un objet dans un panier. Vérifie que chaque atelier est stable et sans angle dangereux.", "Les cavaliers découvrent les ateliers au pas. Ils réalisent ensuite un circuit, un cavalier à la fois, en privilégiant la précision et le calme plutôt que la vitesse.", "Faire deux ateliers seulement et accompagner les débutants. | Ajouter un choix de parcours ou une transition entre deux ateliers."),
                    ("La mission des couleurs", "Plots de 3 ou 4 couleurs", "Dispose des plots colorés sur un grand espace. Associe chaque couleur à une action simple : tourner, marcher, s’arrêter ou passer entre deux plots.", "Le coach annonce une couleur. Les cavaliers cherchent le repère et réalisent l’action annoncée en gardant leurs distances. Change les consignes progressivement.", "Utiliser deux couleurs et des actions au pas. | Enchaîner deux couleurs ou ajouter une transition."),
                    ("Le relais sans vitesse", "Plots et 2 objets à déposer", "Prépare deux couloirs larges identiques avec un point de départ et une zone de dépôt. Aucun cavalier ne doit croiser un autre couloir.", "Les équipes passent à tour de rôle au pas ou à l’allure autorisée. Le but est de suivre le tracé et de déposer l’objet calmement, pas d’aller vite.", "Faire le parcours sans relais. | Ajouter une étape de précision au retour."),
                ],
                "Jeux à poney": [
                    ("Le feu tricolore", "Cartons rouge, orange et vert", "Délimite une grande piste avec des zones de circulation. Prévois des arrêts espacés et rappelle le sens de circulation.", "Vert : avancer à l’allure demandée. Orange : ralentir et préparer l’arrêt. Rouge : s’arrêter dans une zone libre. Le coach adapte les annonces et veille aux distances.", "Faire le jeu au pas avec des annonces lentes. | Ajouter une transition maîtrisée sur le signal vert."),
                    ("La chasse aux objets", "Objets légers, plots et panier", "Place des objets légers dans une zone accessible et sécurisée, puis un panier dans une autre zone. Les objets ne doivent pas être au sol dans une trajectoire de passage.", "Un cavalier à la fois va chercher un objet et le dépose dans le panier. Les autres attendent dans une zone définie. On valorise le calme et la précision.", "Le coach remet l’objet au cavalier à l’arrêt. | Ajouter un détour entre les zones."),
                    ("Le chemin des animaux", "Plots et images d’animaux", "Crée un chemin large avec trois stations. À chaque station, affiche une image d’animal et une action simple à réaliser à l’arrêt ou au pas.", "Les cavaliers suivent le chemin, s’arrêtent à une station et nomment l’animal ou réalisent l’action proposée. Le coach veille à ce que le jeu reste calme et sans précipitation.", "Deux stations seulement. | Ajouter une station ou demander une transition avant l’arrêt."),
                ],
                "Travail à pied": [
                    ("Le parcours en main", "Plots, barres au sol et cônes", "À pied, construis un parcours avec un slalom large, une barre au sol et un arrêt dans une zone. Chaque cheval ou poney passe individuellement.", "Le cavalier conduit en main avec une longe adaptée, garde une distance de sécurité et demande l’arrêt avant chaque atelier. Le coach montre comment se placer sans s’enrouler dans la longe.", "Slalom de trois plots sans barre. | Ajouter un changement de direction ou un arrêt plus précis."),
                    ("Arrêt et départ", "4 plots", "Place quatre plots pour former un chemin avec des zones d’arrêt visibles.", "Le cavalier avance en main, s’arrête à chaque repère, attend que l’animal soit calme puis repart. Récompenser les réponses calmes et garder le chemin dégagé.", "Deux repères au pas. | Ajouter une marche arrière d’un ou deux pas uniquement si l’animal la connaît et que le coach l’encadre."),
                    ("Le passage confiance", "Tapis stable ou barre au sol, plots", "Prépare un passage large avec un tapis bien fixé ou une barre au sol. Vérifie la stabilité, l’absence de glissement et la possibilité de contourner.", "Le cavalier présente l’obstacle à pied, laisse l’animal observer et ne le force pas. Récompenser toute approche calme. Chaque animal peut contourner et revenir plus tard.", "Présenter seulement un plot ou une barre au sol. | Ajouter un second élément familier, sans contrainte ni précipitation."),
                ],
                "Mise en selle": [
                    ("La posture en 3 points", "Plots et repères au sol", "Délimite une piste large avec trois zones où le coach donnera un rappel de position : regard, épaules, jambes. Choisir une allure confortable.", "Les cavaliers font un tour puis se concentrent sur un seul point à chaque zone. Pas d’exercice sans les mains ou de position instable : les mains restent disponibles pour contrôler la monture.", "Rester au pas et travailler un seul repère. | Ajouter une transition entre deux zones."),
                    ("L’équilibre dans les courbes", "4 plots", "Place quatre plots pour dessiner deux grandes courbes opposées, sans angles serrés.", "Les cavaliers suivent les courbes à l’allure adaptée en gardant une position stable. Le coach observe le regard, l’équilibre et la régularité, puis fait une pause.", "Une seule grande courbe au pas. | Enchaîner les courbes avec une transition contrôlée."),
                    ("Le parcours des aides", "Plots et lettres", "Prépare une ligne droite, un cercle large et une zone de transition. Choisis une aide principale à travailler : direction, rythme ou transition.", "Le coach annonce la tâche avant la zone. Les cavaliers la réalisent puis décrivent ce qu’ils ont senti. Garder les exercices courts et adaptés à chaque couple.", "Faire une tâche à la fois au pas. | Enchaîner deux tâches connues."),
                ],
                "Voltige": [
                    ("Préparation à pied", "Tapis, plots, matériel de voltige adapté", "Cet atelier est une préparation au sol uniquement : échauffement, équilibre statique et coordination. La voltige montée nécessite un encadrement qualifié et un cheval équipé adapté.", "Les cavaliers réalisent des exercices simples au sol sur tapis, sous surveillance : posture, équilibre sur deux pieds, coordination des bras. Ne pas réaliser de figures montées dans ce générateur.", "Exercices d’équilibre au sol très simples. | Ajouter une séquence de coordination sur tapis."),
                ],
                "Balade": [
                    ("La balade des repères", "Carte simple ou repères visuels", "Le coach adulte prépare et reconnaît l’itinéraire, vérifie les conditions et prévoit un encadrement adapté. Choisir un parcours connu, sans passage dangereux.", "Avant le départ, rappeler les distances, le comportement en extérieur et les consignes de groupe. Faire des arrêts à des repères définis et vérifier régulièrement que tout le groupe suit.", "Parcours très court sur un espace connu et fermé. | Ajouter un arrêt d’observation ou une question nature, sans changer l’itinéraire reconnu."),
                    ("Observation nature", "Cartes d’observation facultatives", "Choisis un itinéraire reconnu et sûr avec deux points d’arrêt hors de la circulation. Le coach décide si les conditions météo et le groupe permettent la sortie.", "À chaque arrêt, les cavaliers observent un élément naturel et le décrivent. Les montures restent espacées et sous contrôle ; aucun cavalier ne quitte le groupe.", "Faire l’activité dans la carrière avec des images. | Ajouter un troisième point d’observation sur le même itinéraire reconnu."),
                ],
                "Plat": [
                    ("La ligne et la courbe", "4 plots", "Installe une ligne droite et un grand cercle matérialisé par des plots. Les trajectoires doivent rester larges et fluides.", "Les cavaliers alternent ligne droite et cercle en conservant une allure régulière. Le coach demande de préparer la courbe avec le regard et de garder une distance constante.", "Travailler au pas sur un grand cercle. | Ajouter une transition sur la ligne droite."),
                    ("Le rythme régulier", "Lettres ou plots", "Place des repères sur la piste pour identifier trois segments : départ, maintien de l’allure, transition.", "Les cavaliers cherchent une allure stable sur chaque segment puis réalisent une transition préparée. Le coach privilégie la régularité et le calme.", "Une seule allure au pas. | Ajouter une transition pas-trot ou trot-pas adaptée au niveau."),
                    ("Les transitions en douceur", "Deux plots de repère", "Définis une zone de transition entre deux plots sur une ligne droite dégagée.", "Les cavaliers préparent la transition avant la zone, la réalisent sans précipitation et repartent dans une allure régulière. Alterner les cavaliers avec suffisamment d’espace.", "Arrêt et pas. | Enchaîner deux transitions connues avec une pause entre les séries."),
                ],
                "Autre": [
                    ("Le parcours à objectifs", "Plots et matériel disponible", "Avec le matériel indiqué par le coach, installe trois ateliers simples : direction, précision et transition. Retire tout matériel instable ou inadapté.", "Les cavaliers découvrent chaque atelier séparément, puis réalisent le parcours à leur rythme. Le coach choisit un objectif observable et donne un retour positif après chaque passage.", "Deux ateliers au pas. | Ajouter un atelier ou une transition adaptée."),
                    ("Le défi collectif", "Plots et un objet léger", "Prépare une zone de départ, un atelier de précision et une zone d’arrivée. Les cavaliers ne se croisent pas et passent à tour de rôle.", "Le groupe réussit en respectant les consignes, en attendant son tour et en aidant à mémoriser le tracé. Aucun défi de vitesse.", "Faire le défi individuellement avec le coach. | Ajouter un choix de tracé ou une tâche de mémorisation."),
                ],
            }
            choices = exercise_library.get(discipline, exercise_library["Autre"])
            # Choix déterministe à partir des paramètres : mêmes choix = proposition stable.
            key_text = f"{galop}|{discipline}|{niveau}|{int(nb)}|{int(duree)}|{contraintes}"
            idx = sum(ord(ch) for ch in key_text) % len(choices)
            title_ex, material, installation, déroulement, variantes = choices[idx]
            facile, difficile = variantes.split("|", 1)
            if galop in ["Débutant", "Galop 1"] or niveau == "Débutants":
                allure = "au pas, avec un coach qui accompagne et simplifie les consignes"
            elif galop in ["Galop 2", "Galop 3"] or niveau == "En progression":
                allure = "au pas puis au trot si le coach estime le groupe prêt"
            elif galop in ["Galop 4", "Galop 5", "Galop 6", "Galop 7"] and niveau == "Confirmés":
                allure = "à l’allure maîtrisée choisie par le coach, sans rechercher la vitesse"
            else:
                allure = "à une allure adaptée à chaque cavalier, avec une option au pas"
            equipment_note = f"\nMatériel/contraintes renseignés : {contraintes.strip()}" if contraintes.strip() else ""
            warmup_min = max(2, int(int(duree) * 0.2))
            demo_min = max(1, int(int(duree) * 0.1))
            practice_min = max(3, int(int(duree) * 0.5))
            cooldown_min = max(1, int(duree) - warmup_min - demo_min - practice_min)
            generated = f"EXERCICE : {title_ex}\nDiscipline : {discipline} | Galop visé : {galop} | Niveau : {niveau}\nGroupe : {int(nb)} cavalier(s) | Durée : {int(duree)} minutes\n\nOBJECTIFS\n- Travailler la précision, l’écoute des consignes et la régularité.\n- Adapter les aides et la trajectoire à sa monture.\n- Respecter les distances et progresser sans précipitation.\n\nMATÉRIEL\n{material}{equipment_note}\n\nINSTALLATION\n{installation}\n\nDÉROULEMENT (proposition pour {int(duree)} min)\n1. Échauffement — {warmup_min} min : mise en route progressive {allure}.\n2. Démonstration — {demo_min} min : le coach montre le tracé et explique une consigne à la fois.\n3. Exercice — {practice_min} min : {déroulement}\n4. Retour au calme et bilan — {cooldown_min} min : marcher, féliciter et demander aux cavaliers ce qu’ils ont réussi.\n\nCRITÈRES DE RÉUSSITE\n- Le cavalier suit le tracé et respecte les distances.\n- Il garde une allure régulière et prépare ses transitions.\n- Il peut expliquer l’objectif travaillé.\n\nVARIANTE PLUS FACILE\n{facile.strip()}\n\nVARIANTE PLUS DIFFICILE\n{difficile.strip()}\n\nSÉCURITÉ\nLe coach adapte l’exercice au niveau réel de chaque couple, vérifie le matériel et l’espace avant de commencer, organise les passages un par un si nécessaire et arrête l’activité si les conditions ne sont pas sûres. Les variantes ne doivent jamais imposer une hauteur, une vitesse ou une figure non maîtrisée."
            st.session_state["coach_ai_generated"] = generated
            st.session_state["coach_ai_meta"] = {"galop":galop,"discipline":discipline,"niveau":niveau,"nb":int(nb),"duree":int(duree),"title":title_ex}
            st.rerun()

        generated = st.session_state.get("coach_ai_generated", "")
        if generated:
            st.divider()
            st.subheader("Exercice généré — modifiable")
            edited = st.text_area("Tu peux corriger ou compléter l’exercice avant de l’enregistrer", value=generated, height=420, key="coach_ai_editable")
            meta = st.session_state.get("coach_ai_meta", {})
            title = st.text_input("Titre à enregistrer", value=str(meta.get("title", "Exercice — " + str(meta.get("discipline", "Équitation")))), key="coach_ai_title")
            if st.button("💾 Enregistrer dans mes cours personnels", use_container_width=True, key="coach_ai_save"):
                if not title.strip() or not edited.strip():
                    st.error("Le titre et le contenu sont nécessaires.")
                else:
                    execute("""INSERT INTO coach_personal_courses
                        (coach_id,title,discipline,galop,niveau,nb_cavaliers,duree,contenu)
                        VALUES (?,?,?,?,?,?,?,?)""",
                        (int(st.session_state.user_id),title.strip(),meta.get("discipline",""),meta.get("galop",""),meta.get("niveau",""),int(meta.get("nb",1)),int(meta.get("duree",45)),edited.strip()))
                    st.success("Exercice enregistré dans tes cours personnels !")
                    st.session_state.pop("coach_ai_generated", None)
                    st.session_state.pop("coach_ai_meta", None)
                    st.rerun()

    # Dispatch : la fenêtre sélectionnée est affichée après définition des rubriques.
    opened = st.session_state.get("coach_open_section")
    section_functions = {
        0:_coach_section_0, 1:_coach_section_1, 2:_coach_section_2,
        3:_coach_section_3, 4:_coach_section_4, 5:_coach_section_5,
        6:_coach_section_6, 7:_coach_section_7, 8:_coach_section_8,
        9:_coach_section_9, 10:_coach_daily_assignments,
        11:_coach_section_11, 12:_coach_section_12, 13:_coach_section_13,
        14:_coach_section_14, 15:_coach_section_15, 16:_coach_section_16,
        17:_coach_section_17, 18:_coach_section_18,
        19:_coach_personal_courses, 20:_coach_ai_exercise
    }
    if opened in section_functions:
        section_functions[opened]()


def coach_registration_page():

    st.header("Créer un compte coach")

    st.info(
        "Deux comptes coach maximum peuvent être créés. "
        "Chaque coach choisit son propre identifiant et son mot de passe."
    )

    code_secret = coach_setup_code()

    if not code_secret:
        st.error(
            "Le responsable doit d'abord configurer COACH_SETUP_CODE "
            "dans les Secrets de Streamlit."
        )
        return

    nombre_coachs = one("SELECT COUNT(*) AS total FROM coaches")["total"]

    if nombre_coachs >= 2:
        st.warning("Les deux comptes coachs sont déjà créés.")
        return

    with st.form("coach_registration"):
        nom = st.text_input("Nom du coach")
        username = st.text_input("Choisir son identifiant")
        password = st.text_input(
            "Choisir son mot de passe",
            type="password"
        )
        confirm = st.text_input(
            "Confirmer le mot de passe",
            type="password"
        )
        code = st.text_input(
            "Code d'inscription fourni par le responsable",
            type="password"
        )

        ok = st.form_submit_button("Créer mon compte coach")

        if ok:
            if not all([nom, username, password, confirm, code]):
                st.error("Tous les champs sont obligatoires.")
            elif code != code_secret:
                st.error("Code d'inscription incorrect.")
            elif len(password) < 10:
                st.error("Choisis un mot de passe d'au moins 10 caractères.")
            elif password != confirm:
                st.error("Les deux mots de passe ne correspondent pas.")
            elif one(
                "SELECT id FROM coaches WHERE username=?",
                (username.strip(),)
            ):
                st.error("Cet identifiant est déjà utilisé.")
            else:
                try:
                    execute(
                        """INSERT INTO coaches (username,password,nom)
                        VALUES (?,?,?)""",
                        (
                            username.strip(),
                            hash_password(password),
                            nom.strip()
                        )
                    )
                    st.success(
                        "Compte coach créé ! Tu peux maintenant te connecter."
                    )
                except psycopg.Error:
                    st.error("Erreur pendant la création du compte.")


# =========================================================
# NAVIGATION GENERALE
# =========================================================

if st.session_state.role == "family":
    family_page()

elif st.session_state.role == "coach":
    coach_page()

elif st.session_state.role == "stable_staff":
    stable_staff_page()

else:
    public_page()

    st.divider()

    with st.expander("Espace réservé à la création des comptes coachs"):
        coach_registration_page()

st.divider()
st.caption("AC Équitation — Application de gestion du club")
