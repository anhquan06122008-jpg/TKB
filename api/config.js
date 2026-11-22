/* ==========================================================================
   QLHT / TKB — Public Runtime Configuration Endpoint (/api/config)
   Modeled on QEnglish Cloud: exposes ONLY public Supabase URL & Anon Key so
   every phone, laptop, GitHub Pages, or Vercel client can log in 24/7 over
   HTTPS/WSS without running a local server.
   NEVER returns SUPABASE_SERVICE_ROLE_KEY or VAPID_PRIVATE_KEY!
   ========================================================================== */

"use strict";

function getPublicConfig() {
    const supabaseUrl = (process.env.SUPABASE_URL || "").trim().replace(/\/+$/, "");
    const supabaseAnonKey = (process.env.SUPABASE_ANON_KEY || "").trim();
    const authConfigured = Boolean(supabaseUrl && supabaseAnonKey);

    return {
        ok: true,
        app: "QLHT / EduMate TKB",
        authConfigured,
        supabaseUrl: authConfigured ? supabaseUrl : "",
        supabaseAnonKey: authConfigured ? supabaseAnonKey : "",
        checkedAt: new Date().toISOString()
    };
}

module.exports = async function handler(req, res) {
    res.setHeader("Access-Control-Allow-Origin", process.env.ALLOWED_ORIGIN || "*");
    res.setHeader("Access-Control-Allow-Methods", "GET, OPTIONS");
    res.setHeader("Access-Control-Allow-Headers", "Content-Type, Authorization");
    res.setHeader("Cache-Control", "no-store");

    if (req.method === "OPTIONS") {
        return res.status(204).end();
    }
    if (req.method !== "GET") {
        return res.status(405).json({ ok: false, error: "Method Not Allowed" });
    }

    return res.status(200).json(getPublicConfig());
};

module.exports.getPublicConfig = getPublicConfig;
