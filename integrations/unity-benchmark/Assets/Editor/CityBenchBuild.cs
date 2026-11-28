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
    [Serializable] private sealed class Review { public string status; }

    [MenuItem("AssetForge/Build isolated benchmark")]
    public static void Build()
    {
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

    private static IEnumerator BuildScenes()
    {
        var input = Required("ASSETFORGE_PACKAGES");
        var motion = Required("ASSETFORGE_BENCH_MOTION");
        var output = Required("ASSETFORGE_PLAYER");
        var profile = Required("ASSETFORGE_BENCH_PROFILE");
        if (profile != "current" && profile != "light") throw new ArgumentException(profile);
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
        pipeline.supportsDynamicBatching = false;
        EditorUtility.SetDirty(pipeline);
        GraphicsSettings.defaultRenderPipeline = pipeline;
        QualitySettings.renderPipeline = pipeline;
        PlayerSettings.SetUseDefaultGraphicsAPIs(BuildTarget.StandaloneLinux64, false);
        PlayerSettings.SetGraphicsAPIs(BuildTarget.StandaloneLinux64, new[] {GraphicsDeviceType.Vulkan});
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
            city.occlusionBytes = StaticOcclusionCulling.umbraDataSize;
            if (city.occlusionBytes <= 0) throw new InvalidOperationException($"Occlusion bake failed for {scenario.name}");
            EditorSceneManager.MarkSceneDirty(scene);
            EditorSceneManager.SaveScene(scene, filename);
            scenes.Add(filename);
        }
        AssetDatabase.SaveAssets();
        var report = BuildPipeline.BuildPlayer(scenes.ToArray(), output, BuildTarget.StandaloneLinux64, BuildOptions.Development);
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
        for (var i = 0; i < city.buildings.Length; i++)
        {
            var item = Place(building, city.transform, Parcel(i, side, parcel), i * 90);
            var lod = item.GetComponent<LODGroup>();
            if (profile == "light") PromoteLighterLevel(lod);
            var front = lod.GetLODs()[0].renderers;
            foreach (var renderer in front)
                GameObjectUtility.SetStaticEditorFlags(renderer.gameObject, StaticEditorFlags.OccluderStatic);
            foreach (var renderer in item.GetComponentsInChildren<MeshRenderer>())
                GameObjectUtility.SetStaticEditorFlags(renderer.gameObject,
                    GameObjectUtility.GetStaticEditorFlags(renderer.gameObject) | StaticEditorFlags.OccludeeStatic);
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
        area.center = Vector3.up * city.span * .5f;
        area.size = Vector3.one * city.span * 2.7f;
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

    private static GameObject ImportPackage(string input, string category)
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

    private static GameObject ImportMotion(string source, string profile, string category)
    {
        var folder = $"{Root}/{category}-motion";
        Directory.CreateDirectory(folder);
        var fbx = $"{folder}/motion.fbx";
        var input = Path.Combine(source, profile, category);
        var review = JsonUtility.FromJson<Review>(File.ReadAllText(Path.Combine(input, "review.json")));
        if (review == null || (review.status != "needs_review" && review.status != "failed_motion_screen"))
            throw new InvalidOperationException($"Missing motion test artifact for {category}.");
        File.Copy(Path.Combine(input, "motion.fbx"), fbx, true);
        AssetDatabase.ImportAsset(fbx, ImportAssetOptions.ForceSynchronousImport);
        var importer = (ModelImporter)AssetImporter.GetAtPath(fbx);
        importer.animationType = category == "npc" ? ModelImporterAnimationType.Legacy : ModelImporterAnimationType.None;
        importer.importAnimation = category == "npc";
        importer.materialImportMode = ModelImporterMaterialImportMode.ImportStandard;
        importer.SaveAndReimport();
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

    private static Material LoadOrCreateMaterial(string path, Color color)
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

    private static string Required(string key) => Environment.GetEnvironmentVariable(key)
        ?? throw new InvalidOperationException($"Set {key}.");
}
