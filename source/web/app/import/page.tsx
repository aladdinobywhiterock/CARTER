import { ImportForm } from "../../components/ImportForm";

export const dynamic = "force-dynamic";

export default function ImportPage() {
  return (
    <main>
      <h1 style={{ fontSize: "1.5rem", margin: "0 0 0.25rem" }}>Importer un portefeuille</h1>
      <p style={{ color: "var(--ink-muted)", marginTop: 0, maxWidth: "48rem" }}>
        L&apos;import utilisateur est un adaptateur de première classe : il ne
        dépend d&apos;aucune autorisation de source externe. Les données que vous
        collez ne sont pas revendues ni publiées ; elles servent à calculer un
        rapport.
      </p>
      <ImportForm />
    </main>
  );
}
