# Privacy, safety and model limitations

- Access and refresh tokens are kept in iOS Keychain or Android Keystore through Expo SecureStore. Guest navigation tokens are also stored there. Passwords are not persisted.
- GPS is requested only for user-selected location use or a session explicitly started by the user. Background updates are sent to the configured API and cleared/stopped when navigation ends. No offline GPS replay queue is implemented.
- The local API reports raw navigation GPS as ephemeral and not persisted. This app does not retain a location history. Session state may survive app restart in SecureStore so the user can resume/stop the active task.
- Environmental values preserve server freshness, source status and attribution. An absent value is rendered unavailable, never as zero. A degraded result is labeled.
- EHES is experimental; regional pollution and route concentration-time quantities are modeled proxies; grid spacing is not source measurement resolution. They are not personal inhaled doses, medical guidance, or safe/unsafe exposure claims.
- PURA's time-discretized forecast search is approximate. No approved calibrated uncertainty or operational ML predictor is represented.
- Navigation instructions are generic route-following text in the current API, not street-level turn-by-turn guidance. Watch the route and surroundings.
- No route, map, air-quality or weather fixture is presented as live coverage. An empty local area catalog means no route can be planned until the local API has real active data.

Before releasing, review privacy text against the deployment's actual retention policy, provider licenses, app store permissions and background-location disclosure. These documents describe the checked-in client behavior and backend contract, not a legal assessment.
