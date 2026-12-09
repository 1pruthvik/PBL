# UI/UX review for ModelGuard

The interface draws on common dashboard conventions from open-source frontend ecosystems, while keeping a simple static site and a local Python service. No third-party UI components, templates, or visual assets were copied into this project.

## References reviewed

- [shadcn/ui](https://github.com/shadcn-ui/ui) — composable interface patterns and accessible controls; the project currently uses native HTML controls rather than adding a React dependency.
- [Three.js](https://github.com/mrdoob/three.js) — WebGL rendering library used for the interactive protection scene. The browser bundle is built locally from the npm package and its license notice is retained in the bundle.
- [Next boilerplate with shadcn-compatible dashboard components](https://github.com/uday-a/next-boilerplate) — dashboard layout patterns; this project does not adopt that full-stack starter.
- [Ecogrid AI](https://github.com/Nikhil-creat/ecogrid-ai) — surfaced in GitHub repository search for 3D security dashboards; used only as a visual-concept reference, not as source code.

These links are project discovery references, not endorsements or claims of a formal usability study. No general web-page browsing or independent accessibility audit was performed in this work session.

## UI decisions applied

- Separate Overview and Protection Center pages, so the 3D request lifecycle is one click away rather than competing with the research dashboard.
- Clear authorization scope and model ownership indicators; distinguish live model-derived metrics from explanatory visualization.
- A Three.js scene shows the query client, API gateway/policy boundary and owned teacher model, with animated query/response packets and a guided walkthrough tied to a real local run.
- The overview prioritizes teacher-model metadata, actual held-out accuracy, queries, substitute agreement, defense toggles and traceable recent run IDs.
- Responsive sidebar and controls, labels for key actions, an explicit no-data state, API-offline/error messages and mobile layout rules.
- Color is paired with text/status labels; the scene is supplementary and a lifecycle step list remains visible beside it.

## Known UX/accessibility follow-up

The visualization should be tested in target browsers with WebGL disabled, keyboard-only navigation, screen readers, reduced-motion settings and WCAG contrast tooling. The current scene has a textual lifecycle alongside it, but is not yet a fully keyboard-manipulable 3D object or independently audited accessible application.
