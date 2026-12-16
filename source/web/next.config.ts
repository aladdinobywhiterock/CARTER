import type { NextConfig } from "next";

/**
 * Configuration volontairement minimale.
 *
 * Aucun en-tête permissif n'est ajouté : pas de `unsafe-eval`, pas de
 * `connect-src *`. Le frontend ne parle qu'à l'API POLYRISK, côté serveur.
 */
const nextConfig: NextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  async headers() {
    return [
      {
        source: "/(.*)",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Referrer-Policy", value: "no-referrer" },
          { key: "Permissions-Policy", value: "geolocation=(), microphone=(), camera=()" },
        ],
      },
    ];
  },
};

export default nextConfig;
