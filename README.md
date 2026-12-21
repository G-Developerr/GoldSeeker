# GoldSeeker

**Προσωπική πλατφόρμα έρευνας κρυπτονομισμάτων και οικονομικής διαχείρισης, που τρέχει στον δικό σου υπολογιστή.**

GoldSeeker is a self-hosted personal crypto research and financial management
system. Capital preservation first, intelligent growth second.

> Το GoldSeeker κάνει έρευνα και υπολογισμούς. Δεν εγγυάται κέρδη και **δεν αγοράζει ποτέ μόνο του**.

## Βασικοί κανόνες

1. **Κανόνας #1: καμία πληρωμή χωρίς το δικό σου ΟΚ.** Ξεκινά με €0: μόνο δωρεάν πηγές και τοπικό μοντέλο AI.
2. **Πρώτα η προστασία του κεφαλαίου.** Τα όρια είναι γραμμένα στον κώδικα και δεν τα παρακάμπτει ούτε η AI.
3. **Ποτέ επινοημένα δεδομένα.** Ό,τι είναι άγνωστο εμφανίζεται ως άγνωστο.

Δες το [docs/RULES.md](docs/RULES.md).

## Τι λειτουργεί σήμερα (Φάση 1)

- Λογαριασμός ιδιοκτήτη με κωδικό, **2FA**, κλείδωμα μετά από αποτυχίες, ιστορικό ενεργειών
- **Κρυπτογραφημένο Οικονομικό Προφίλ** (AES-256-GCM): εισόδημα, έξοδα, οφειλές, αποταμιεύσεις, στόχοι
- Κάθε αλλαγή είναι **πρόχειρο** μέχρι να την εγκρίνεις, με προβολή του τι αλλάζει
- Υπολογισμός περισσεύματος, **αποθεματικού έκτακτης ανάγκης**, μηνιαίου ορίου για κρυπτό και μέγιστης ζημιάς
- **Προφίλ προστασίας**: Πολύ συντηρητικό, Συντηρητικό, Ισορροπημένο
- **Πλατφόρμες Αγοράς**: Revolut X (ενεργή), Revolut app, Crypto.com, Binance, Kraken, με σύγκριση χρεώσεων
- **Κανόνας #1**: κλειδωμένες πληρωμένες υπηρεσίες, εγκρίσεις ορίων, βιβλίο εξόδων
- Εξαγωγή όλων των δεδομένων σου και οριστική διαγραφή
- Κρυπτογραφημένα backups και επαναφορά

Τι έρχεται μετά: [docs/ROADMAP.md](docs/ROADMAP.md). Η μηχανή έρευνας (Φάση 2) και ο κύκλος κάθε 3 ώρες (Φάση 5) **δεν έχουν υλοποιηθεί ακόμα**.

## Γρήγορη εκκίνηση με Docker

Χρειάζεσαι [Docker Desktop](https://www.docker.com/products/docker-desktop/) (Windows/macOS) ή Docker Engine (Linux).

```bash
git clone https://github.com/G-Developerr/GoldSeeker.git
cd GoldSeeker
cp .env.example .env
python3 scripts/generate_secrets.py
```

Αντέγραψε τις τιμές που τυπώνει το τελευταίο βήμα μέσα στο `.env`, και κράτα **αντίγραφο του `GOLDSEEKER_ENCRYPTION_KEYS` κάπου ασφαλές εκτός υπολογιστή**. Χωρίς αυτό τα οικονομικά δεδομένα δεν ανοίγουν.

```bash
docker compose up -d --build
```

Άνοιξε το http://localhost:3000, δημιούργησε τον λογαριασμό σου και ενεργοποίησε αμέσως το 2FA.

Περισσότερα (εγκατάσταση χωρίς Docker, ενημέρωση, backup, πρόβλημα–λύση): [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## Τεκμηρίωση

| Έγγραφο | Περιεχόμενο |
|---|---|
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | Αρχιτεκτονική, ροές, σχεδιασμός μηχανής έρευνας |
| [DATABASE.md](docs/DATABASE.md) | Πίνακες βάσης, τι κρυπτογραφείται |
| [SECURITY.md](docs/SECURITY.md) | Μέτρα ασφαλείας και προστασία δεδομένων |
| [RULES.md](docs/RULES.md) | Οι κανόνες που δεσμεύουν όλο το σύστημα |
| [INTEGRATIONS.md](docs/INTEGRATIONS.md) | Πηγές δεδομένων, δωρεάν και πληρωμένες |
| [ROADMAP.md](docs/ROADMAP.md) | Φάσεις ανάπτυξης |
| [DEPLOYMENT.md](docs/DEPLOYMENT.md) | Εγκατάσταση, ενημέρωση, backup |

## Ανάπτυξη

```bash
cd backend && pip install -r requirements-dev.txt && ruff check . && pytest
cd frontend && npm ci && npm run lint && npm run typecheck && npm run build
```

Τα tests τρέχουν σε SQLite και PostgreSQL. Το CI στο GitHub Actions τρέχει επίσης έλεγχο ευπαθειών στις εξαρτήσεις, build των Docker images και σάρωση για secrets.

## Τεχνολογίες

Next.js 16 · React 19 · TypeScript · Tailwind CSS 4 · FastAPI · Pydantic · SQLAlchemy 2 · Alembic · PostgreSQL 16 · Docker

---

Ιδιωτικό λογισμικό του ιδιοκτήτη. Δεν αποτελεί επενδυτική συμβουλή.
