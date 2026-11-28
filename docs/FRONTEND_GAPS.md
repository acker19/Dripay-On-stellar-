# Frontend Gaps — Backend Handoff

| Page | Control or data | What the template expects | Missing on backend |
| :--- | :--- | :--- | :--- |
| `base_app.html` | Global search bar | `GET` route `search` with `?q=` | `search` URL & view |
| `base_app.html` | Notifications bell | `GET` route `notifications` | `notifications` URL & view |
| `components/_sidebar.html` | Notifications link | `GET` route `ben_notifications` | Role-scoped notifications route |
| `org/home.html` | Locked vs Released chart | `chart_data` JSON (`1D`, `7D`, `1M`, `3M` series) | `chart_data` context in `org_home` |
| `org/home.html` | Retry schedule button | `POST` to `org_schedule_retry` | `org_schedule_retry` HTMX fragment |
| `org/ledger.html` | Live ledger polling | `GET` `org_ledger_fragment` every 10s | `org_ledger_fragment` URL & view |
| `org/vault.html` | Deposit receipt drawer | `GET` `org_deposit_receipt` into `#modal-root` | HTMX drawer partial |
| `org/drawers/deposit_receipt.html` | Download PDF | `GET` `org_deposit_receipt_pdf` | ReportLab deposit PDF helper |
| `org/applications.html` | Review drawer | `GET` `org_application_drawer` | HTMX drawer trigger |
| `org/drawers/application.html` | Approve button | `POST` `org_application_approve` | HTMX response |
| `org/beneficiaries.html` | View profile link | `GET` `org_beneficiary_detail` | `org_beneficiary_detail` URL & view |
| `org/wizard/step3.html`, `step4.html` | Multi-step wizard | `POST` `org_wizard_step`, `org_wizard_confirm` | Server-side wizard step endpoints |
| `platform/orgs.html` | View organisation | `GET` `platform_org_detail` | `platform_org_detail` URL & view |
| `public/landing.html`, `public/login.html` | Apply for support | `GET` `apply` (no slug) | Public org directory / apply selector |
