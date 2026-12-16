import type { Metadata } from "next";

import { ScopeBanner, SiteHeader } from "../components/Chrome";
import { isDataIngestionAuthorised } from "../lib/config";
import "./globals.css";

export const metadata: Metadata = {
  title: "POLYRISK — analyse de risque en lecture seule",
  description:
    "Plateforme d'analyse de risque POLYRISK v0.6.5. Aucun ordre, aucune signature, aucun mouvement de fonds.",
  robots: { index: false, follow: false },
};

/**
 * En-tête et bandeau de périmètre sont dans la mise en page racine : ils sont
 * donc présents sur toutes les pages et ne peuvent pas être omis par une page
 * qui les aurait oubliés.
 */
export default function RootLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="fr">
      <body>
        <SiteHeader />
        <ScopeBanner ingestionAuthorised={isDataIngestionAuthorised()} />
        {children}
      </body>
    </html>
  );
}
