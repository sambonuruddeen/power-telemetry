# Initial Bilateral Registry and Mapping Notes

The seed file creates all 26 bilateral station records supplied by the user. It only inserts a topic mapping where a topic was present in the supplied sample and the station association was reasonably clear. Unmatched stations remain registered with no topic; they are not silently mapped based on name similarity.

Some sample topics carry a location segment that differs from the user's station description (for example, Phoenix Steel is described as Ikorodu while the sample topic contains `ogun`). The seed preserves the user's station location and the literal topic. Confirm these discrepancies with the telemetry publisher before treating topic path segments as authoritative location metadata.

Before production, review every seeded mapping and complete the remaining mappings. The screenshot topic register is a useful source for conventional power-station topics, but it does not provide a complete confirmed mapping for all bilateral entities.
