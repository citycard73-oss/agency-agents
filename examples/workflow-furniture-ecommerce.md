# Workflow Example: Furniture E-commerce Website Launch

## Scenario

A local furniture retailer needs a conversion-focused website to sell sofas, beds, tables, and storage solutions online in the US market. They need fast launch, clear catalog navigation, trust-building UX, and ad-ready landing pages.

## Objective

Ship a production-ready furniture sales website that can:

- Showcase category and product pages with strong visual hierarchy
- Capture purchases and financing requests
- Support SEO for local and national discovery
- Integrate analytics, CRM capture, and support handoff

## Agent Orchestration Plan

### 1) Product + Research Foundation

- **Product Manager** defines launch scope (MVP vs post-MVP)
- **Trend Researcher** validates category demand and seasonal patterns
- **UX Researcher** maps buyer journeys ("browse inspiration" vs "ready to buy")

**Outputs:** feature scope, prioritized backlog, personas, funnel map.

### 2) Brand + Content Direction

- **Brand Guardian** defines trustworthy, premium-but-accessible positioning
- **Technical Writer** creates copy system for category, product, FAQ, and policy pages
- **SEO Blog Writer** creates search-targeted page briefs (e.g., "small apartment sectional")

**Outputs:** messaging system, tone guide, reusable content templates.

### 3) Design + Frontend Build

- **UI Designer** creates responsive design system (cards, filters, PDP blocks)
- **Frontend Developer** implements pages and components with accessibility defaults
- **Conversion Rate Optimizer** reviews cart and checkout friction points

**Outputs:** responsive storefront UI, reusable component library, conversion improvements.

### 4) Backend + Commerce Operations

- **Backend Architect** defines product, inventory, order, and coupon APIs
- **Database Optimizer** tunes category/filter queries and stock checks
- **DevOps Automator** sets CI/CD, image optimization pipeline, and rollback safety

**Outputs:** scalable backend, fast catalog filtering, deploy pipeline.

### 5) Launch Growth + Support Readiness

- **Growth Hacker** builds launch offer and retention loops (email/SMS)
- **Paid Social Strategist** and **PPC Strategist** prepare ad funnels
- **Support Responder** publishes shipping, returns, and delivery playbooks

**Outputs:** acquisition plan, campaign assets, customer support SOPs.

## Recommended MVP Feature Set

1. Homepage with top categories, featured collections, trust badges
2. Category pages with filtering (price, size, material, color, availability)
3. Product detail pages with gallery, dimensions, shipping ETA, financing CTA
4. Cart + checkout with guest mode and delivery options
5. Lead capture for "design consultation" and "back in stock" alerts
6. CMS blocks for promotions and seasonal collections
7. Analytics events: view_item, add_to_cart, begin_checkout, purchase

## Suggested Technical Stack

- **Frontend:** Next.js + TypeScript + Tailwind CSS
- **Backend:** Node.js (NestJS or Express) + PostgreSQL
- **Search/Filtering:** Postgres indexes first; Elasticsearch/OpenSearch if needed
- **Media:** CDN + automated image resizing/webp conversion
- **Payments:** Stripe
- **Analytics:** GA4 + server-side event forwarding
- **CRM/Email:** HubSpot or Klaviyo

## Delivery Timeline (6 Weeks)

- **Week 1:** discovery, architecture, content system, wireframes
- **Week 2:** design system + frontend scaffolding
- **Week 3:** catalog, PDP, and filtering implementation
- **Week 4:** cart/checkout + tracking + integrations
- **Week 5:** QA, performance, accessibility, SEO polish
- **Week 6:** launch, campaign activation, post-launch monitoring

## Success Metrics

- Conversion rate from sessions to orders
- Add-to-cart rate per traffic source
- Checkout completion rate
- Revenue per visitor
- Organic traffic growth to high-intent category pages
- Support ticket volume per 100 orders

## Example Prompt You Can Reuse

```text
Build an MVP furniture e-commerce website for the US market in 6 weeks.
Prioritize conversion, SEO, and fast mobile performance.
Deliver: sitemap, wireframes, component list, API schema, launch backlog,
analytics events, and 30-day post-launch optimization plan.
```
