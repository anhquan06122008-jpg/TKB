# QLHT Design System & Architecture Specification

**Mode:** Operate (Precision Academic Operations Workspace)  
**Design Read:** Linear / Cron / Notion Calendar caliber productivity workspace for university students — quiet tonal surfaces, 1px hairline structure, crisp Be Vietnam Pro + JetBrains Mono typography with tabular numerals, single disciplined Cobalt accent, uniform 1.75px-stroke SVG iconography, zero emoji-as-UI-icons, zero purple-indigo gradients, zero neon glows.

---

## 1. Three-Layer Token Architecture

### Layer 1 — Primitives
- **Neutrals (Dark Graphite Scale):** `#090A0F`, `#0D1017`, `#121620`, `#171C28`, `#1C2232`, `#252C3D`, `#6C7689`, `#9CA6B8`, `#F3F5F8`
- **Neutrals (Light Alabaster Scale):** `#FFFFFF`, `#FBFBFC`, `#F6F7F9`, `#F0F2F5`, `#EAECEF`, `#DCDFE6`, `#6B7280`, `#4B5563`, `#111827`
- **Brand Cobalt Accent:** `#3B82F6` (dark primary), `#2563EB` (dark hover), `#1D4ED8` (light primary), `#1E40AF` (light hover)
- **Semantic Status:** Emerald `#10B981` / `#059669`, Amber `#F59E0B` / `#D97706`, Rose `#EF4444` / `#DC2626`

### Layer 2 — Semantic Tokens
| Token | Dark Mode | Light Mode | Purpose |
|---|---|---|---|
| `--bg-main` | `#090A0F` | `#F6F7F9` | Root canvas |
| `--bg-sidebar` | `#0D1017` | `#FBFBFC` | Navigation rail & header chrome |
| `--bg-card` | `#121620` | `#FFFFFF` | Primary work surfaces & grid |
| `--bg-input` | `#161B26` | `#F8F9FB` | Form fields & inset surfaces |
| `--bg-hover` | `#1C2232` | `#F0F2F5` | Interactive hover surface |
| `--border` | `rgba(255,255,255,0.10)` | `#DCDFE6` | Primary structural hairlines |
| `--border-light` | `rgba(255,255,255,0.06)` | `#EAECEF` | Subtle grid & row dividers |
| `--text-main` | `#F3F5F8` | `#111827` | Primary legible text (>= 12:1 contrast) |
| `--text-muted` | `#9CA6B8` | `#4B5563` | Secondary metadata (>= 5.5:1 contrast) |
| `--primary` | `#3B82F6` | `#1D4ED8` | Primary CTA, active selection, focus ring |
| `--primary-hover` | `#2563EB` | `#1E40AF` | Primary hover state |
| `--primary-light` | `rgba(59,130,246,0.14)` | `rgba(29,78,216,0.08)` | Subtle accent tint |

### Layer 3 — Typography, Spacing, Radius & Motion
- **Font Family:** `'Be Vietnam Pro', system-ui, -apple-system, sans-serif` (UI & Vietnamese copy) + `'JetBrains Mono', ui-monospace, monospace` (times, course codes, ISO dates, sync timestamps).
- **Scale:** `11px` micro-badges · `12px` metadata/labels · `13px` nav & controls · `14px` body · `16px` section title · `18px` modal title · `20px` view title.
- **Numerals:** `font-variant-numeric: tabular-nums` enforced on all times, calendar dates, countdowns, and metrics.
- **Radius:** `--radius-sm: 6px` (controls/inputs) · `--radius-md: 10px` (cards/pills) · `--radius-lg: 14px` (modals/panels).
- **Motion:** `150ms cubic-bezier(0.22, 1, 0.36, 1)` for state transitions; zero decorative bounce/glow/infinite animations; respects `prefers-reduced-motion`.

---

## 2. Visual Audit Fixes Verified
1. **Desktop FAB Overlap Eliminated:** `.fab-btn` hidden on desktop (`>= 769px`, where top header `+ Thêm lịch` handles creation) and shown cleanly on mobile (`<= 768px`).
2. **Vertical Density Restored:** Header compacted to `52px`, toolbar compacted to single `44px` strip, grid cells refined to `76px` min-height.
3. **Today Column Indicator:** Replaced harsh white box in dark mode with subtle cobalt tint (`rgba(59,130,246,0.08)`), 2px top accent bar, and circular cobalt badge around the day number only.
4. **Zero Emoji Chrome:** All navigation, header, toolbar, KPI, and schedule card icons use uniform `1.75px`-stroke inline SVGs with explicit closing tags.
5. **No One-Sided Stripe Anti-Pattern:** Replaced `border-left: 5px` on rounded cards with full subtle borders + leading semantic indicator dots/badges.
