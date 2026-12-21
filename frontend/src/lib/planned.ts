// Screens from the product spec that are not built yet. Each one gets a real page that says
// plainly what it will do, in which phase, and what already works today: no fake data.

export type PlannedFeature = {
  title: string;
  phase: number;
  summary: string;
  will: string[];
  needs?: string;
  today: { href: string; label: string }[];
};

export const PLANNED: Record<string, PlannedFeature> = {
  "smart-money": {
    title: "Smart Money",
    phase: 3,
    summary: "Κινήσεις μεγάλων πορτοφολιών και ροές από/προς ανταλλακτήρια, μόνο από δημόσια blockchain δεδομένα.",
    will: [
      "Μεγάλες μεταφορές για τα νομίσματα που παρακολουθείς",
      "Ροές προς ανταλλακτήρια (πιθανή πίεση πώλησης) και από αυτά",
      "Συγκέντρωση κατόχων (πόσο ανήκει στα 10 μεγαλύτερα πορτοφόλια)",
    ],
    needs:
      "Για να χαρακτηριστεί σωστά μια μεταφορά (π.χ. «προς ανταλλακτήριο») χρειάζεται αξιόπιστη λίστα διευθύνσεων. Μέχρι να υπάρχει δωρεάν πηγή, δεν δείχνουμε μαντεψιές.",
    today: [
      { href: "/news", label: "Ειδήσεις" },
      { href: "/research", label: "Θεμελιώδη στο Κέντρο Έρευνας" },
    ],
  },
  backtesting: {
    title: "Backtesting Lab",
    phase: 6,
    summary: "Δοκιμή της στρατηγικής σε ιστορικά δεδομένα, για να ξέρουμε αν τα σήματα θα δούλευαν στο παρελθόν.",
    will: ["Ιστορικά κεριά από δωρεάν πηγές", "Αποτελέσματα με χρεώσεις και slippage", "Σύγκριση με απλή αγορά-και-κράτηση"],
    today: [{ href: "/research", label: "Ιστορικό σημάτων στο Κέντρο Έρευνας" }],
  },
  paper: {
    title: "Paper Trading",
    phase: 6,
    summary: "Εικονικές αγορές με ψεύτικα χρήματα, για τους πρώτους 2 μήνες του πλάνου σου.",
    will: ["Εικονικό πορτοφόλι σε €", "Ίδιοι κανόνες και χρεώσεις με τα αληθινά", "Μηνιαία αναφορά επιδόσεων"],
    today: [{ href: "/research", label: "Κέντρο Έρευνας AI" }],
  },
  reports: {
    title: "Ιστορικές Αναφορές",
    phase: 7,
    summary: "Μηνιαίες και ετήσιες αναφορές για το τι έκανε το σύστημα και πόσο αξιόπιστα ήταν τα σήματα.",
    will: ["Ακρίβεια σημάτων (Brier score)", "Εξέλιξη αποθεματικού και επενδύσεων", "Εξαγωγή σε PDF/CSV"],
    today: [{ href: "/security", label: "Εξαγωγή δεδομένων στην Ασφάλεια" }],
  },
  health: {
    title: "Υγεία Συστήματος",
    phase: 7,
    summary: "Αν όλα δουλεύουν: κύκλοι έρευνας, βάση δεδομένων, χώρος στον δίσκο, backups.",
    will: ["Χρόνος τελευταίου επιτυχημένου κύκλου", "Σφάλματα των τελευταίων ημερών", "Κρυπτογραφημένα backups και επαναφορά"],
    today: [{ href: "/data-sources", label: "Πηγές Δεδομένων" }],
  },
};
