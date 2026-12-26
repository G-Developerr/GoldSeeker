import { PHONE } from "@/lib/where";

export type NavItem = { href: string; label: string; icon: string; words: string };
export type NavGroup = { group: string; items: NavItem[]; folded?: boolean };

// `icon`: one 20×20 stroke path. `words`: what else someone may type to find the page (no accents).
const ALL: NavGroup[] = [
  {
    group: "Κύρια",
    items: [
      { href: "/", label: "Ημερήσια Σύνοψη", icon: "M3 9l7-6 7 6v8h-5v-5H8v5H3z", words: "αρχικη home σημερα ημερα πρωι νομισματα μου αγορασμενα report daily" },
      { href: "/overview", label: "Στόχοι και πορεία", icon: "M10 3v2M10 15v2M3 10h2M15 10h2M5 5l1.4 1.4M13.6 13.6L15 15M5 15l1.4-1.4M13.6 6.4L15 5M10 7a3 3 0 1 0 0 6 3 3 0 0 0 0-6z", words: "επισκοπηση στοχοι σερι καταταξη overview" },
      { href: "/weekly", label: "Η εβδομάδα σου", icon: "M3 5h14v12H3zM3 8h14M7 3v3M13 3v3", words: "κυριακη ανασκοπηση weekly" },
      { href: "/market", label: "Αγορά", icon: "M3 16l4-5 3 3 6-8M12 6h4v4", words: "τιμες νομισματα market" },
      { href: "/ecosystems", label: "Οικοσυστήματα", icon: "M10 4a2 2 0 1 0 0 4 2 2 0 0 0 0-4zM5 12a2 2 0 1 0 0 4 2 2 0 0 0 0-4zM15 12a2 2 0 1 0 0 4 2 2 0 0 0 0-4zM9 7.8L6 12.2M11 7.8l3 4.4M7 14h6", words: "δικτυα solana ethereum κλαδοι tvl eth btc defi meme sectors ecosystems" },
      { href: "/opportunities", label: "Κορυφαίες Ευκαιρίες", icon: "M10 3l2.1 4.5 4.9.6-3.6 3.4.9 4.9L10 14l-4.3 2.4.9-4.9L3 8.1l4.9-.6z", words: "σηματα υποψηφια signals top" },
      { href: "/watchlist", label: "Παρακολούθηση", icon: "M2 10s3-5 8-5 8 5 8 5-3 5-8 5-8-5-8-5zM10 8a2 2 0 1 0 0 4 2 2 0 0 0 0-4z", words: "λιστα watchlist ορια τιμης" },
      { href: "/news", label: "Ειδήσεις", icon: "M3 4h11v12H5a2 2 0 0 1-2-2zM14 8h3v6a2 2 0 0 1-2 2M6 7h5M6 10h5M6 13h3", words: "νεα news rss" },
      { href: "/research", label: "Κέντρο Έρευνας AI", icon: "M9 3a6 6 0 1 0 0 12A6 6 0 0 0 9 3zM13.5 13.5L17 17", words: "σαρωση κυκλος research scan" },
      { href: "/notifications", label: "Ειδοποιήσεις", icon: "M10 3a5 5 0 0 0-5 5v3l-1.5 3h13L15 11V8a5 5 0 0 0-5-5zM8 16a2 2 0 0 0 4 0", words: "telegram email καμπανακι alerts" },
      { href: "/smart-money", label: "Smart Money", icon: "M3 10h3l2-5 4 10 2-5h3", words: "φαλαινες whales ροες πιεση αγοραστες πωλητες" },
    ],
  },
  {
    group: "Χρήματα",
    items: [
      { href: "/portfolio", label: "Χαρτοφυλάκιο", icon: "M3 6h14v10H3zM7 6V4h6v2M3 10h14", words: "θεσεις αγορες πωλησεις κινησεις revolut portfolio" },
      { href: "/wallets", label: "Πορτοφόλια", icon: "M3 6h12a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zM3 6l9-3v3M13.5 11.5v.01", words: "wallet διευθυνση ledger metamask phantom υπολοιπο blockchain" },
      { href: "/guard", label: "Φύλακας", icon: "M4 17V9h3v8M4 9l3-3h3v11M10 6l3-3h3v14M2 17h16", words: "stop προστασια ακυρωση πτωση bitcoin παυση ζημιες guard" },
      { href: "/check", label: "Πριν αγοράσεις", icon: "M4 10l4 4 8-9M3 17h14", words: "ελεγχος να αγορασω να βαλω φαναρι οριο check πριν αγορασεις πουλησεις πωληση πουλησω sell" },
      { href: "/plan", label: "Μηνιαίο πλάνο", icon: "M4 5h12v12H4zM4 9h12M7 3v4M13 3v4M7.5 13l2 2 3.5-4", words: "δοσεις καθε μηνα bitcoin ethereum σταθερη αγορα πλανο dca" },
      { href: "/pnl", label: "Κέρδη / Ζημιές", icon: "M4 16V9M10 16V4M16 16v-5", words: "pnl κερδος ζημια" },
      { href: "/risk", label: "Διαχείριση Ρίσκου", icon: "M10 3l6 2v5c0 4-3 6-6 7-3-1-6-3-6-7V5z", words: "ορια ασφαλεια risk drawdown" },
      { href: "/finance", label: "Οικονομικό Προφίλ", icon: "M10 4a3 3 0 1 0 0 6 3 3 0 0 0 0-6zM4 17c0-3 3-5 6-5s6 2 6 5", words: "εισοδημα εξοδα αποθεματικο μισθος" },
      { href: "/expenses", label: "Έξοδα του μήνα", icon: "M4 3h12v14l-2-1.5L12 17l-2-1.5L8 17l-2-1.5L4 17zM7 7h6M7 10h6", words: "ξοδεψα πραγματικα εσοδα εξοδα μηνας λογαριασμοι budget" },
      { href: "/venues", label: "Πλατφόρμες Αγοράς", icon: "M4 8l1-4h10l1 4M4 8v8h12V8M4 8h12M8 16v-4h4v4", words: "ανταλλακτηριο revolut χρεωσεις προμηθειες exchange" },
      { href: "/tax", label: "Φόρος & αποδεικτικά", icon: "M5 3h10v14l-2.5-1.5L10 17l-2.5-1.5L5 17zM8 12l4-5M8 7.5v.01M12 11.5v.01", words: "φορος εφορια 500 αφορολογητο αποδειξεις παραστατικα φακελος λογιστης tax" },
      { href: "/statement", label: "Ετήσια κατάσταση", icon: "M5 3h7l3 3v11H5zM12 3v3h3M7.5 10h5M7.5 13h5", words: "λογιστης εφορια excel csv" },
    ],
  },
  {
    group: "Μάθηση",
    items: [
      { href: "/paper", label: "Paper Trading", icon: "M3 10l14-6-5 13-3-5z", words: "εικονικα χρηματα εξασκηση ψευτικα stop" },
      { href: "/journal", label: "Ημερολόγιο αποφάσεων", icon: "M5 3h10v14H5zM8 3v14M10.5 7h2.5M10.5 10h2.5", words: "σκεπτικο γιατι λογοι μαθημα journal" },
      { href: "/truth", label: "Πίνακας Αλήθειας", icon: "M4 4h12v12H4zM4 8h12M9 8v8M11.5 12l1 1 2-2.5", words: "σηματα κερδη ζημιες χασουρες αποτελεσμα ολα truth" },
      { href: "/race", label: "Τρεις κανόνες", icon: "M3 15c4 0 4-9 8-9h6M3 9c4 0 5 6 9 6h5", words: "συγκριση αργη ταση κανονας αγωνας slow trend race" },
      { href: "/learning", label: "Ακρίβεια Σημάτων", icon: "M10 3a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM10 7a3 3 0 1 0 0 6 3 3 0 0 0 0-6z", words: "αποτελεσματα ποσοστο brier" },
      { href: "/backtesting", label: "Backtesting Lab", icon: "M8 3h4M9 3v5l-5 8h12l-5-8V3", words: "δοκιμη ιστορικο παρελθον" },
      { href: "/reports", label: "Ιστορικές Αναφορές", icon: "M4 4h12v12H4zM7 13v-3M10 13V7M13 13v-5", words: "μηνας αναφορα reports" },
    ],
  },
  {
    group: "Σύστημα",
    folded: true,
    items: [
      { href: "/rule-1", label: "Κανόνας #1 · Έξοδα", icon: "M10 3a7 7 0 1 0 0 14 7 7 0 0 0 0-14zM12.5 7.5A3 3 0 1 0 12.5 12.5M6 9h4M6 11h4", words: "πληρωμη κοστος budget δωρεαν" },
      { href: "/security", label: "Ασφάλεια & Δεδομένα", icon: "M5 9h10v8H5zM7 9V6a3 3 0 0 1 6 0v3", words: "2fa κωδικος backup επαναφορα κλειδι εξαγωγη" },
      { href: "/devices", label: "Κινητό & τάμπλετ", icon: "M6 2.5h8v15H6zM9 15h2", words: "τηλεφωνο συσκευες iphone ipad android tablet tailscale qr εγκατασταση συνδεση" },
      { href: "/health", label: "Υγεία Συστήματος", icon: "M3 10h3l2-4 3 8 2-4h4", words: "παρασκηνιο windows κλειστο προβλημα αναβαθμιση εκδοση update ενημερωση" },
      { href: "/improvements", label: "Αιτήματα βελτίωσης", icon: "M4 4h12v9H9l-4 3v-3H4zM10 6v3M10 11v.01", words: "χαλασε λειπει προβλημα σφαλμα ιδεα διορθωση claude github bug" },
      { href: "/data-sources", label: "Πηγές Δεδομένων", icon: "M10 3c4 0 6 1 6 2.5S14 8 10 8 4 7 4 5.5 6 3 10 3zM4 5.5v9C4 16 6 17 10 17s6-1 6-2.5v-9M4 10c0 1.5 2 2.5 6 2.5s6-1 6-2.5", words: "coingecko binance api" },
      { href: "/roadmap", label: "Οδικός Χάρτης", icon: "M3 5l5-2 4 2 5-2v12l-5 2-4-2-5 2zM8 3v12M12 5v12", words: "φασεις εκδοσεις τι νεο" },
    ],
  },
];

/** Accounts, backups and updates of the computer: nothing to do there from inside the phone. */
const COMPUTER_ONLY = ["/security", "/health"];

export const NAV: NavGroup[] = PHONE ? ALL.map((g) => ({ ...g, items: g.items.filter((i) => !COMPUTER_ONLY.includes(i.href)) })) : ALL;
