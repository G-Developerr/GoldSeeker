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
};
