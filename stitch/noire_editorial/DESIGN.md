# Design System: Midnight Paper Editorial

## 1. Overview & Creative North Star
**Creative North Star: "The Cinematic Curator"**

This design system is not a utility; it is a gallery. It rejects the "app-like" density of traditional SaaS interfaces in favor of high-end editorial storytelling. Inspired by the fluid, ethereal motion of luxury digital ateliers, the system utilizes "Midnight Paper"—a concept where the interface feels like ink suspended in a dark, infinite void. 

We break the "template" look through **extreme typographic scale shifts**, **intentional asymmetry**, and **cinematic pacing**. The goal is to make the user feel like they are flipping through a limited-edition art book. Every interaction must feel intentional, every transition fluid, and every layout a balanced composition of light and shadow.

---

## 2. Colors & Tonal Depth
The palette is rooted in a pure `#000000` void, allowing secondary and tertiary accents to glow with a neon-like precision against the darkness.

### The Palette
- **Background:** `#131313` (System Default) / `#000000` (Hero/High-Impact)
- **Primary (The Glow):** `#cebdff` (A soft, ethereal lavender)
- **Secondary (The Mint):** `#69dabd`
- **Tertiary (The Amber):** `#ffba35`
- **Surface Tiers:** From `surface_container_lowest` (#0e0e0e) to `surface_bright` (#393939).

### The "No-Line" Rule
Traditional 1px solid borders are strictly prohibited for sectioning. They create visual noise that breaks the cinematic immersion. Instead:
1.  **Tonal Transitions:** Define sections by shifting from `surface` (#131313) to `surface_container_low` (#1b1b1b).
2.  **Negative Space:** Use the Spacing Scale (specifically tokens `16` and `20`) to create "islands" of content that sit naturally in the void.

### Glass & Gradient Rule
To move beyond a flat "Material" feel, use **Glassmorphism** for floating elements (Modals, Navigation Bars). Apply `surface_container` at 60% opacity with a `20px` backdrop blur. 
*   **Signature Textures:** For primary CTAs, use a subtle linear gradient from `primary` (#cebdff) to `primary_container` (#9c79ff) at a 135-degree angle. This provides a "soul" to the button that flat color cannot achieve.

---

## 3. Typography: The Editorial Voice
Typography is our primary tool for hierarchy. We use **Inter** not as a standard sans-serif, but as a high-fashion typeface through manipulation of tracking and weight.

- **Display (The Hero):** `display-lg` (3.5rem) should be used sparingly. Use `tracking-widest` (at least 0.2em) for all-caps titles. 
    *   *Example:* `R E P O L E N S`
- **Headlines:** `headline-md` (1.75rem). These should feel like captions in a magazine—often placed asymmetrically or overlapping the edge of an image.
- **Body:** `body-md` (0.875rem) in `on_surface_variant` (#cbc3d7). Never use pure white for long-form text; the "soft-white" prevents eye strain against the black background.
- **Label & Nav:** All-caps, `tracking-widest`, `label-sm`. This is the signature of the "Midnight Paper" aesthetic.

---

## 4. Elevation & Depth
In a pure black environment, traditional drop shadows are invisible. We achieve depth through **Tonal Layering**.

- **The Layering Principle:** 
    - **Base:** `surface` (#131313)
    - **Nested Component:** `surface_container_low` (#1b1b1b)
    - **Interactive Element:** `surface_container_high` (#2a2a2a)
- **Ambient Shadows:** When an element must "float" (e.g., a luxury product card), use a shadow with a `60px` blur, 4% opacity, using the `primary` color (#cebdff) instead of black. This creates a "subtle glow" rather than a shadow.
- **The Ghost Border:** If a boundary is required for accessibility, use `outline_variant` at **10% opacity**. It should be felt, not seen.

---

## 5. Components

### Buttons
- **Primary:** Gradient fill (`primary` to `primary_container`), `none` roundedness (sharp corners) or `sm` (0.125rem). Text is all-caps `label-md` with `tracking-widest`.
- **Secondary:** Ghost variant. A `Ghost Border` (10% opacity) with `on_surface` text. On hover, the border opacity increases to 40%.
- **Tertiary:** Text only, underlined with a `primary` 1px line that expands from the center on hover.

### Input Fields
- **Styling:** Minimalist bottom-border only (10% opacity). 
- **Active State:** The bottom border transforms into a `primary` color line, sweeping from left to right.
- **Labels:** `label-sm` floating above the input in `primary` color.

### Cards & Lists
- **Prohibition:** No divider lines. Use `1.4rem` (Spacing `4`) of vertical padding between list items.
- **Depth:** Cards use `surface_container_low`. On hover, they shift to `surface_container_high` with a fluid 400ms transition.

### Luxury Loading Sequences
- **The Sweep:** Use ultra-thin (1px) lines that travel along the edges of the viewport or containers. These "sweeping lines" should use the `primary` color and move with an `ease-in-out` cubic-bezier curve.

---

## 6. Do’s and Don’ts

### Do:
- **Use Asymmetry:** Place a small label in the far top-right of a section to balance a large headline in the bottom-left.
- **Embrace the Dark:** Allow large areas of the screen to remain pure `#000000`. Content needs room to breathe.
- **Fluid Motion:** Every hover state should have a slight delay or a "soft" ease to mimic physical materials.

### Don't:
- **Don't use 100% white (#FFFFFF) for body text.** It is too harsh. Use `on_surface_variant`.
- **Don't use standard "Rounded" corners.** Stick to `none` (0px) or `sm` (0.125rem) to maintain a sophisticated, architectural feel.
- **Don't crowd the UI.** If you think you need more content, you probably need more whitespace.
- **Don't use center-alignment for everything.** Editorial layouts thrive on left-aligned text blocks balanced by right-aligned images.

---

## 7. Design Tokens (Quick Ref)
- **Rounding:** `sm: 0.125rem`, `md: 0.375rem`
- **Spacing:** `20: 7rem` (Section spacing), `4: 1.4rem` (Component spacing)
- **Borders:** Always use `outline_variant` at `0.1` alpha.