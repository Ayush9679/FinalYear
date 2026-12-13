# Map provider configuration

## Development

The local `.env.example` uses OpenFreeMap Liberty:

```text
https://tiles.openfreemap.org/styles/liberty
```

OpenFreeMap states that its public instance is free to use in applications, needs no API key, and permits commercial use. The service is offered as-is without an availability guarantee, so this is suitable for development and evaluation only. Its published attribution is **OpenFreeMap © OpenMapTiles Data from OpenStreetMap**. The app keeps MapLibre's native attribution control enabled; use that control to view the style's source attribution.

The current [Terms of Service](https://openfreemap.org/tos/) require the person integrating the public service to be at least 18. Confirm that condition before using the public endpoint in this project.

The style and tile source remain environment-configured through `EXPO_PUBLIC_MAP_STYLE_URL`. No API key or private credential is embedded. Do not rely on the public endpoint as production infrastructure. Select a provider with appropriate availability, privacy, and usage terms for a release; retain that provider's attribution and set its style URL through the release environment.

## Source documents

- [OpenFreeMap service and attribution](https://openfreemap.org/)
- [OpenFreeMap mobile quick start](https://openfreemap.org/quick_start/)
- [OpenFreeMap terms of service](https://openfreemap.org/tos/)
