# AssetForge · Unity URP

1. Install the bundled `unity/Editor` and `unity/Runtime` scripts once in an URP project, under `Assets/AssetForgeIntegration/`. Keep the `Editor` directory name.
2. Extract each asset into its own directory under `Assets/`. Keep `model.fbx`, `assetforge-import.json`, `textures/` and, when present, `impostor/` together. The remaining GLB, BLEND and quality files can live outside Unity.
3. Select `assetforge-import.json` and run **Assets → AssetForge → Build URP prefab**. The editor writes `AssetForge.prefab` and the associated materials next to the FBX. Drag the prefab into a validation scene.
4. Inspect the LOD thresholds, scales, colliders and impostor frames in the target URP version. Material textures use sRGB for color, normal-map import for tangent normals and linear red-metallic/alpha-smoothness packing.

The decoder treats `relativeHeight` as Unity screen-relative height. Atlas coordinates are pixels from the bottom left. Directional atlases have 16 frames at 35° and 55° elevation. Older atlases retain azimuth-only selection. The importer prompts for confirmation if the package has gaps in its LOD chain. Projected proxy materials carry the lighting of the source views. Measure transitions and rendering costs in the target Unity scene.
