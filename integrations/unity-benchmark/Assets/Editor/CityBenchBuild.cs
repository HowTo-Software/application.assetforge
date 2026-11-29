using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.RegularExpressions;
using UnityEditor;
using UnityEditor.Build.Reporting;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.Universal;

public static class CityBenchBuild
{
    private const string Root = "Assets/BenchmarkGenerated";
    [Serializable] internal sealed class Review { public string status; }

    [MenuItem("AssetForge/Build isolated benchmark")]
    public static void Build()
    {
        // ASSETFORGE_BENCH_PLAYER_ONLY=1: rebuild ONLY the player from the scenes (and baked occlusion data) already in the project: no re-import, no re-bake.
        // Needed when the player must be rebuilt for a reason that does not change the scenes (e.g. enabling the Umbra module, without which the player ignores the baked data).
        if (Environment.GetEnvironmentVariable("ASSETFORGE_BENCH_PLAYER_ONLY") == "1")
        {
            try { BuildPlayerOnly(); if (Application.isBatchMode) EditorApplication.Exit(0); }
            catch (Exception error) { Debug.LogException(error); if (Application.isBatchMode) EditorApplication.Exit(1); }
            return;
        }
        var build = BuildScenes();
        void Update()
        {
            try
            {
                if (build.MoveNext()) return;
                EditorApplication.update -= Update;
                if (Application.isBatchMode) EditorApplication.Exit(0);
            }
            catch (Exception error)
            {
                EditorApplication.update -= Update;
                Debug.LogException(error);
                if (Application.isBatchMode) EditorApplication.Exit(1);
            }
        }
        EditorApplication.update += Update;
    }

    private static void BuildPlayerOnly()
    {
        var output = Required("ASSETFORGE_PLAYER");
        var scenarios = JsonUtility.FromJson<CityBench.ScenarioFile>(File.ReadAllText(Required("ASSETFORGE_BENCH_CASES"))).cases;
        var scenes = new List<string> {$"{Root}/Bootstrap.unity"};
        scenes.AddRange(scenarios.Select(scenario => $"{Root}/{scenario.name}.unity"));
        var missing = scenes.Where(path => !File.Exists(path)).ToArray();
        if (missing.Length > 0) throw new InvalidOperationException("Player-only build needs the existing scenes; missing: " + string.Join(", ", missing));
        // Same graphics settings as BuildScenes (the pipeline asset already exists in the project).
        var pipeline = AssetDatabase.LoadAssetAtPath<UniversalRenderPipelineAsset>($"{Root}/URP.asset");
        if (pipeline == null) throw new InvalidOperationException("URP.asset missing: run a full build first.");
        pipeline.useSRPBatcher = false;
#if !UNITY_6000_6_OR_NEWER
        pipeline.supportsDynamicBatching = false;
#endif
        EditorUtility.SetDirty(pipeline);
        GraphicsSettings.defaultRenderPipeline = pipeline;
        QualitySettings.renderPipeline = pipeline;
        var buildTarget = BuildTarget.StandaloneWindows64;
        PlayerSettings.runInBackground = true;
        PlayerSettings.SetUseDefaultGraphicsAPIs(buildTarget, false);
        PlayerSettings.SetGraphicsAPIs(buildTarget, new[] {GraphicsDeviceType.Direct3D11});
        AssetDatabase.SaveAssets();
        var report = BuildPipeline.BuildPlayer(scenes.ToArray(), output, buildTarget, BuildOptions.Development);
        if (report.summary.result != BuildResult.Succeeded)
            throw new InvalidOperationException($"Unity build failed: {report.summary.result}");
    }

    private static IEnumerator BuildScenes()
    {
        var input = Required("ASSETFORGE_PACKAGES");
        var motion = Required("ASSETFORGE_BENCH_MOTION");
        var output = Required("ASSETFORGE_PLAYER");
        var profile = Required("ASSETFORGE_BENCH_PROFILE");
        // current / light: original profiles. p<N>k: intermediate profiles (LOD0 of building/vehicle and the NPC mesh decimated to ~N thousand triangles,
        // LOD1+ unchanged, rigid vehicle like `light`); they take the full-LOD-chain path (no LOD promotion) exactly like `current`.
        if (profile != "current" && profile != "light" && !Regex.IsMatch(profile, @"^p\d{1,3}k$")) throw new ArgumentException(profile);
        var scenarios = JsonUtility.FromJson<CityBench.ScenarioFile>(
            File.ReadAllText(Required("ASSETFORGE_BENCH_CASES"))).cases;
        if (scenarios == null || scenarios.Length == 0 || scenarios.Any(s => s == null ||
            !Regex.IsMatch(s.name ?? "", @"^[a-z0-9-]+$") || s.buildings < 1 || s.npcs < 1 || s.vehicles < 1) ||
            scenarios.GroupBy(s => s.name).Any(group => group.Count() != 1))
            throw new InvalidOperationException("Invalid scenario file.");

        Directory.CreateDirectory(Root);
        var raster = LoadOrCreate<UniversalRendererData>($"{Root}/Renderer.asset");
        var pipelinePath = $"{Root}/URP.asset";
        var pipeline = AssetDatabase.LoadAssetAtPath<UniversalRenderPipelineAsset>(pipelinePath);
        if (pipeline == null)
        {
            pipeline = UniversalRenderPipelineAsset.Create(raster);
            AssetDatabase.CreateAsset(pipeline, pipelinePath);
        }
        pipeline.useSRPBatcher = false;
#if !UNITY_6000_6_OR_NEWER
        pipeline.supportsDynamicBatching = false;
#endif
        EditorUtility.SetDirty(pipeline);
        GraphicsSettings.defaultRenderPipeline = pipeline;
        QualitySettings.renderPipeline = pipeline;
        var windows = Application.platform == RuntimePlatform.WindowsEditor;
        var buildTarget = windows ? BuildTarget.StandaloneWindows64 : BuildTarget.StandaloneLinux64;
        PlayerSettings.runInBackground = true;
        PlayerSettings.SetUseDefaultGraphicsAPIs(buildTarget, false);
        PlayerSettings.SetGraphicsAPIs(buildTarget, new[] {windows ? GraphicsDeviceType.Direct3D11 : GraphicsDeviceType.Vulkan});
        var ground = LoadOrCreateMaterial($"{Root}/Ground.mat", new Color(.22f, .25f, .27f));

        EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        var building = ImportPackage(input, "building");
        var vehicle = ImportPackage(input, "vehicle");
        var npcMotion = ImportMotion(motion, profile, "npc");
        var carMotion = profile == "current" ? ImportMotion(motion, profile, "vehicle") : null;
        var controller = new GameObject("AssetForge Benchmark").AddComponent<CityBench>();
        controller.profile = profile;
        controller.scenarios = scenarios;
        var bootstrap = $"{Root}/Bootstrap.unity";
        EditorSceneManager.SaveScene(controller.gameObject.scene, bootstrap);
        var scenes = new List<string> {bootstrap};
        foreach (var scenario in scenarios)
        {
            var city = BuildCity(scenario, profile, building, vehicle, npcMotion, carMotion, ground);
            var scene = city.gameObject.scene;
            var filename = $"{Root}/{scenario.name}.unity";
            EditorSceneManager.SaveScene(scene, filename);
            if (!StaticOcclusionCulling.GenerateInBackground())
                throw new InvalidOperationException($"Occlusion bake could not start for {scenario.name}");
            while (StaticOcclusionCulling.isRunning) yield return null;
            // Unity 6.6 can generate the asset before reporting a nonzero in-memory size.
            yield return null;
            EditorSceneManager.MarkSceneDirty(scene);
            EditorSceneManager.SaveScene(scene, filename);
            AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
            var bake = AssetDatabase.GetDependencies(filename)
                .FirstOrDefault(path => path.EndsWith("/OcclusionCullingData.asset", StringComparison.Ordinal));
            if (bake == null || !File.Exists(bake))
                throw new InvalidOperationException($"Occlusion bake was not linked to {scenario.name}");
            city.occlusionBytes = new FileInfo(bake).Length;
            EditorSceneManager.MarkSceneDirty(scene);
            EditorSceneManager.SaveScene(scene, filename);
            scenes.Add(filename);
        }
        AssetDatabase.SaveAssets();
        var report = BuildPipeline.BuildPlayer(scenes.ToArray(), output, buildTarget, BuildOptions.Development);
        if (report.summary.result != BuildResult.Succeeded)
            throw new InvalidOperationException($"Unity build failed: {report.summary.result}");
    }

    private static CityBenchScene BuildCity(CityBench.Scenario data, string profile, GameObject building, GameObject vehicle,
        GameObject npcMotion, GameObject carMotion, Material ground)
    {
        EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        var city = new GameObject(data.name).AddComponent<CityBenchScene>();
        var side = Mathf.CeilToInt(Mathf.Sqrt(data.buildings));
        var parcel = Mathf.Max(8, building.GetComponent<LODGroup>().size * 1.15f);
        city.span = side * parcel;
        city.view = new GameObject("City camera", typeof(Camera), typeof(AudioListener)).GetComponent<Camera>();
        city.view.nearClipPlane = .3f;
        city.view.farClipPlane = Mathf.Max(250, city.span * 3.5f);
        var sun = new GameObject("Sun").AddComponent<Light>();
        sun.type = LightType.Directional;
        sun.transform.rotation = Quaternion.Euler(50, -30, 0);
        var plane = GameObject.CreatePrimitive(PrimitiveType.Plane);
        plane.name = "City ground";
        plane.transform.localScale = Vector3.one * city.span * .16f;
        plane.GetComponent<MeshRenderer>().sharedMaterial = ground;
        UnityEngine.Object.DestroyImmediate(plane.GetComponent<Collider>());

        city.buildings = new GameObject[data.buildings];
        city.bakeOccluders = new GameObject("Bake-only building occluders");
        city.bakeOccluders.transform.SetParent(city.transform);
        for (var i = 0; i < city.buildings.Length; i++)
        {
            var item = Place(building, city.transform, Parcel(i, side, parcel), i * 90);
            var lod = item.GetComponent<LODGroup>();
            // Both profiles bake the same archived light mesh, independent of their rendered LOD chain.
            foreach (var renderer in lod.GetLODs()[1].renderers)
            {
                var mesh = renderer.GetComponent<MeshFilter>().sharedMesh;
                var proxy = new GameObject("Building occluder", typeof(MeshFilter), typeof(MeshRenderer));
                proxy.transform.SetParent(city.bakeOccluders.transform);
                proxy.transform.SetPositionAndRotation(renderer.transform.position, renderer.transform.rotation);
                proxy.transform.localScale = renderer.transform.lossyScale;
                proxy.GetComponent<MeshFilter>().sharedMesh = mesh;
                proxy.GetComponent<MeshRenderer>().sharedMaterials = renderer.sharedMaterials;
                GameObjectUtility.SetStaticEditorFlags(proxy, StaticEditorFlags.OccluderStatic);
            }
            if (profile == "light") PromoteLighterLevel(lod);
            foreach (var renderer in item.GetComponentsInChildren<MeshRenderer>())
                GameObjectUtility.SetStaticEditorFlags(renderer.gameObject, StaticEditorFlags.OccludeeStatic);
            city.buildings[i] = item;
        }
        city.npcs = new Animation[data.npcs];
        for (var i = 0; i < city.npcs.Length; i++)
        {
            var pos = Parcel(i % data.buildings, side, parcel) +
                new Vector3(parcel * .37f, 0, ((i % 3) - 1) * 2f);
            var item = Place(npcMotion, city.transform, pos, i * 67);
            city.npcs[i] = item.GetComponentInChildren<Animation>();
            var lod = item.AddComponent<LODGroup>();
            lod.SetLODs(new[] {new LOD(.012f, item.GetComponentsInChildren<SkinnedMeshRenderer>())});
            lod.RecalculateBounds();
        }
        city.vehicles = new CityBenchScene.Vehicle[data.vehicles];
        for (var i = 0; i < city.vehicles.Length; i++)
        {
            var pos = Parcel(i % data.buildings, side, parcel) + new Vector3(parcel * .49f, 0, parcel * .47f);
            var item = Place(vehicle, city.transform, pos, 0);
            var group = item.GetComponent<LODGroup>();
            var wheels = Array.Empty<CityBenchScene.Wheel>();
            if (carMotion != null)
            {
                var animated = Place(carMotion, item.transform, pos, 0);
                var levels = group.GetLODs();
                Retire(levels[0].renderers);
                levels[0].renderers = animated.GetComponentsInChildren<Renderer>();
                group.SetLODs(levels);
                group.RecalculateBounds();
                wheels = animated.GetComponentsInChildren<MeshRenderer>()
                    .Where(renderer => renderer.name.StartsWith("wheel_", StringComparison.OrdinalIgnoreCase))
                    .Select(renderer =>
                    {
                        // The smallest local extent is the thickness of the tire.
                        var size = renderer.GetComponent<MeshFilter>().sharedMesh.bounds.size;
                        var axis = size.x <= size.y && size.x <= size.z ? Vector3.right :
                            size.y <= size.z ? Vector3.up : Vector3.forward;
                        var half = renderer.bounds.extents;
                        return new CityBenchScene.Wheel {part = renderer.transform, axis = axis,
                            radius = Mathf.Max(.05f, half.y)};
                    }).ToArray();
                if (wheels.Length == 0) throw new InvalidOperationException("No wheels in segmented vehicle.");
            }
            else PromoteLighterLevel(group);
            city.vehicles[i] = new CityBenchScene.Vehicle {root = item.transform, origin = pos, wheels = wheels};
        }

        var area = new GameObject("Occlusion bake volume").AddComponent<OcclusionArea>();
        area.center = Vector3.up * city.span * .36f;
        area.size = new Vector3(1.9f, .80f, 1.9f) * city.span;
        return city;
    }

    private static Vector3 Parcel(int i, int side, float spacing) =>
        new((i % side - (side - 1) * .5f) * spacing, 0, (i / side - (side - 1) * .5f) * spacing);

    private static GameObject Place(GameObject prefab, Transform parent, Vector3 point, float heading)
    {
        var item = (GameObject)PrefabUtility.InstantiatePrefab(prefab, parent);
        item.transform.SetPositionAndRotation(point, Quaternion.Euler(0, heading, 0));
        return item;
    }

    private static void PromoteLighterLevel(LODGroup group)
    {
        var levels = group.GetLODs();
        if (levels.Length < 2 || !levels[1].renderers.Any(r => r.GetComponent<MeshFilter>()?.sharedMesh != null))
            throw new InvalidOperationException($"Missing lighter mesh for {group.name}");
        Retire(levels[0].renderers);
        group.SetLODs(levels.Skip(1).ToArray());
        group.RecalculateBounds();
    }

    private static void Retire(Renderer[] renderers)
    {
        foreach (var renderer in renderers)
        {
            renderer.enabled = false;
            renderer.sharedMaterials = Array.Empty<Material>();
            if (renderer.TryGetComponent<MeshFilter>(out var mesh)) mesh.sharedMesh = null;
        }
    }

    internal static GameObject ImportPackage(string input, string category)
    {
        var source = Path.Combine(input, category);
        var folder = $"{Root}/{category}";
        Directory.CreateDirectory(folder);
        foreach (var file in new[] {"model.fbx", "assetforge-import.json"})
            File.Copy(Path.Combine(source, file), Path.Combine(folder, file), true);
        foreach (var directory in new[] {"textures", "impostor"})
        {
            var origin = Path.Combine(source, directory);
            if (!Directory.Exists(origin)) continue;
            Directory.CreateDirectory(Path.Combine(folder, directory));
            foreach (var file in Directory.GetFiles(origin, "*.png"))
                File.Copy(file, Path.Combine(folder, directory, Path.GetFileName(file)), true);
        }
        AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
        var prefab = AssetForge.AssetForgeImporter.BuildPrefab($"{folder}/assetforge-import.json",
            Environment.GetEnvironmentVariable("ASSETFORGE_BENCH_ALLOW_PARTIAL") == "1");
        foreach (var material in prefab.GetComponentsInChildren<MeshRenderer>()
            .SelectMany(renderer => renderer.sharedMaterials).Distinct().Where(material => material != null))
        {
            material.enableInstancing = true;
            EditorUtility.SetDirty(material);
        }
        return prefab;
    }

    /// <summary>
    /// The scene drives the NPC through Animation states named exactly "Walk" and "Run" (the legacy Animation component names a state after its clip).
    /// The `current` and `light` FBX files already carry clips with those exact names, so they take no action here (their behaviour is unchanged).
    /// FBX files exported through Blender (the derived pNk profiles) carry "<armature>|Walk" style take names; those are mapped to "Walk"/"Run" through the
    /// importer's clip definitions, keeping the original frame ranges. No clip is removed, disabled or replaced: only renamed on import.
    /// </summary>
    private static void NameNpcClips(ModelImporter importer)
    {
        var defaults = importer.defaultClipAnimations;
        if (new[] {"Walk", "Run"}.All(name => defaults.Any(clip => clip.name == name))) return;
        var renamed = new List<ModelImporterClipAnimation>();
        foreach (var name in new[] {"Walk", "Run"})
        {
            var matches = defaults.Where(clip => clip.name.EndsWith("|" + name, StringComparison.OrdinalIgnoreCase) ||
                clip.name.Equals(name, StringComparison.OrdinalIgnoreCase)).ToArray();
            if (matches.Length != 1)
                throw new InvalidOperationException($"Expected exactly one '{name}' take in the NPC FBX, found {matches.Length}: " + string.Join(", ", defaults.Select(clip => clip.name)));
            var clip = matches[0];
            clip.name = name;
            clip.loopTime = true;
            renamed.Add(clip);
        }
        importer.clipAnimations = renamed.ToArray();
        importer.SaveAndReimport();
    }

    internal static GameObject ImportMotion(string source, string profile, string category)
    {
        var folder = $"{Root}/{category}-motion";
        Directory.CreateDirectory(folder);
        var fbx = $"{folder}/motion.fbx";
        var input = Path.Combine(source, profile, category);
        var review = JsonUtility.FromJson<Review>(File.ReadAllText(Path.Combine(input, "review.json")));
        if (review == null || (review.status != "needs_review" && review.status != "failed_motion_screen"))
            throw new InvalidOperationException($"Missing motion test artifact for {category}.");
        // A previous import of another profile in the same project would leave its .meta (clip definitions, frame ranges) behind: start from default import settings.
        if (File.Exists(fbx)) AssetDatabase.DeleteAsset(fbx);
        File.Copy(Path.Combine(input, "motion.fbx"), fbx, true);
        AssetDatabase.ImportAsset(fbx, ImportAssetOptions.ForceSynchronousImport);
        var importer = (ModelImporter)AssetImporter.GetAtPath(fbx);
        importer.animationType = category == "npc" ? ModelImporterAnimationType.Legacy : ModelImporterAnimationType.None;
        importer.importAnimation = category == "npc";
        importer.materialImportMode = ModelImporterMaterialImportMode.ImportStandard;
        importer.SaveAndReimport();
        if (category == "npc") NameNpcClips(importer);
        importer.ExtractTextures(folder);
        AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
        var model = AssetDatabase.LoadAssetAtPath<GameObject>(fbx);
        var holder = (GameObject)PrefabUtility.InstantiatePrefab(model);
        PrefabUtility.UnpackPrefabInstance(holder, PrefabUnpackMode.Completely, InteractionMode.AutomatedAction);
        var mapped = new Dictionary<Material, Material>();
        foreach (var renderer in holder.GetComponentsInChildren<Renderer>())
        {
            renderer.sharedMaterials = renderer.sharedMaterials.Select(previous =>
            {
                if (previous == null) throw new InvalidOperationException($"Missing material on {renderer.name}");
                if (mapped.TryGetValue(previous, out var match)) return match;
                var material = LoadOrCreateMaterial($"{folder}/Surface-{mapped.Count}.mat", previous.color);
                material.enableInstancing = true;
                material.SetTexture("_BaseMap", previous.mainTexture);
                var normal = previous.HasProperty("_BumpMap") ? previous.GetTexture("_BumpMap") : null;
                if (normal != null)
                {
                    material.SetTexture("_BumpMap", normal);
                    material.EnableKeyword("_NORMALMAP");
                }
                if (previous.HasProperty("_Metallic")) material.SetFloat("_Metallic", previous.GetFloat("_Metallic"));
                if (previous.HasProperty("_Glossiness")) material.SetFloat("_Smoothness", previous.GetFloat("_Glossiness"));
                EditorUtility.SetDirty(material);
                mapped.Add(previous, material);
                return material;
            }).ToArray();
        }
        if (category == "npc")
        {
            if (holder.GetComponentsInChildren<SkinnedMeshRenderer>().Length == 0)
                throw new InvalidOperationException("The imported NPC does not have a skin.");
            var animation = holder.GetComponent<Animation>() ?? holder.AddComponent<Animation>();
            var clips = AssetDatabase.LoadAllAssetsAtPath(fbx).OfType<AnimationClip>().ToArray();
            foreach (var name in new[] {"Walk", "Run"})
            {
                var clip = clips.FirstOrDefault(item => item.name.IndexOf(name, StringComparison.OrdinalIgnoreCase) >= 0);
                if (clip == null) throw new InvalidOperationException($"Missing {name} in the NPC FBX.");
                animation.AddClip(clip, name);
            }
            animation.playAutomatically = false;
            animation.cullingType = AnimationCullingType.BasedOnRenderers;
        }
        var result = PrefabUtility.SaveAsPrefabAsset(holder, $"{folder}/Motion.prefab");
        UnityEngine.Object.DestroyImmediate(holder);
        return result;
    }

    private static T LoadOrCreate<T>(string path) where T : ScriptableObject
    {
        var asset = AssetDatabase.LoadAssetAtPath<T>(path);
        if (asset != null) return asset;
        asset = ScriptableObject.CreateInstance<T>();
        AssetDatabase.CreateAsset(asset, path);
        return asset;
    }

    internal static Material LoadOrCreateMaterial(string path, Color color)
    {
        var mat = AssetDatabase.LoadAssetAtPath<Material>(path);
        if (mat == null)
        {
            mat = new Material(Shader.Find("Universal Render Pipeline/Lit"));
            AssetDatabase.CreateAsset(mat, path);
        }
        mat.SetColor("_BaseColor", color);
        return mat;
    }

    internal static string Required(string key) => Environment.GetEnvironmentVariable(key)
        ?? throw new InvalidOperationException($"Set {key}.");
}
