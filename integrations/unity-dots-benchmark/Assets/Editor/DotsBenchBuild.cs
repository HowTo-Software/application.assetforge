using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;
using UnityEngine.Rendering.Universal;

/// <summary>
/// Builds the DOTS benchmark player from the SAME input packages as the GameObject benchmark (CityBenchBuild.ImportPackage / ImportMotion are reused, not copied), then
/// converts the imported prefabs into the flat data the ECS runtime needs (meshes, materials, LOD thresholds) and bakes the NPC Walk/Run clips into a vertex-animation texture.
/// Run with the same environment variables as CityBenchBuild.Build:
///   ASSETFORGE_PACKAGES, ASSETFORGE_BENCH_MOTION, ASSETFORGE_BENCH_PROFILE (current | light | p&lt;N&gt;k), ASSETFORGE_BENCH_CASES, ASSETFORGE_PLAYER
/// Profile semantics are identical to the GameObject benchmark except that vehicles are always rigid (no wheel animation) and `current` therefore uses the unsegmented LOD chain.
/// </summary>
public static class DotsBenchBuild
{
    private const string Root = "Assets/DotsGenerated";
    private const int VatWidth = 4096, VatFps = 30;
    [Serializable] private sealed class Cases { public DotsBenchData.Scenario[] cases; }

    [MenuItem("AssetForge/Build DOTS benchmark")]
    public static void Build()
    {
        try { BuildPlayer(); if (Application.isBatchMode) EditorApplication.Exit(0); }
        catch (Exception error) { Debug.LogException(error); if (Application.isBatchMode) EditorApplication.Exit(1); }
    }

    private static void BuildPlayer()
    {
        var input = CityBenchBuild.Required("ASSETFORGE_PACKAGES");
        var motion = CityBenchBuild.Required("ASSETFORGE_BENCH_MOTION");
        var output = CityBenchBuild.Required("ASSETFORGE_PLAYER");
        var profile = CityBenchBuild.Required("ASSETFORGE_BENCH_PROFILE");
        var scenarios = JsonUtility.FromJson<Cases>(File.ReadAllText(CityBenchBuild.Required("ASSETFORGE_BENCH_CASES"))).cases;
        if (scenarios == null || scenarios.Length == 0) throw new InvalidOperationException("Invalid scenario file.");
        Directory.CreateDirectory(Root);

        var raster = LoadOrCreate<UniversalRendererData>($"{Root}/Renderer.asset");
        var pipelinePath = $"{Root}/URP.asset";
        var pipeline = AssetDatabase.LoadAssetAtPath<UniversalRenderPipelineAsset>(pipelinePath);
        if (pipeline == null)
        {
            pipeline = UniversalRenderPipelineAsset.Create(raster);
            AssetDatabase.CreateAsset(pipeline, pipelinePath);
        }
        pipeline.useSRPBatcher = true;   // Entities Graphics (BatchRendererGroup) is built on the SRP-batching path; the GameObject benchmark disables it by design (documented difference)
        EditorUtility.SetDirty(pipeline);
        GraphicsSettings.defaultRenderPipeline = pipeline;
        QualitySettings.renderPipeline = pipeline;
        var buildTarget = BuildTarget.StandaloneWindows64;
        PlayerSettings.runInBackground = true;
        PlayerSettings.SetUseDefaultGraphicsAPIs(buildTarget, false);
        PlayerSettings.SetGraphicsAPIs(buildTarget, new[] {GraphicsDeviceType.Direct3D11});

        EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        var building = CityBenchBuild.ImportPackage(input, "building");
        var vehicle = CityBenchBuild.ImportPackage(input, "vehicle");
        var npc = CityBenchBuild.ImportMotion(motion, profile, "npc");

        var meshes = new List<Mesh>();
        var materials = new List<Material>();
        var skipFirst = profile == "light";   // `light` = LOD1 promoted to the top level, exactly like PromoteLighterLevel in the GameObject benchmark
        var kinds = new[]
        {
            FromLodGroup("building", building, skipFirst, meshes, materials),
            FromLodGroup("vehicle", vehicle, skipFirst, meshes, materials),
            null,
        };
        var vat = BakeVat(npc, meshes, materials);
        kinds[2] = vat.kind;

        var go = new GameObject("DOTS Benchmark");
        var data = go.AddComponent<DotsBenchData>();
        data.profile = profile;
        data.scenarios = scenarios;
        data.meshes = meshes.ToArray();
        data.materials = materials.ToArray();
        data.kinds = kinds;
        data.npcWalkFrames = vat.walk;
        data.npcRunFrames = vat.run;
        data.ground = CityBenchBuild.LoadOrCreateMaterial($"{Root}/Ground.mat", new Color(.22f, .25f, .27f));
        go.AddComponent<DotsBench>().data = data;
        var scene = $"{Root}/DotsBench.unity";
        EditorSceneManager.SaveScene(go.scene, scene);
        AssetDatabase.SaveAssets();
        var report = BuildPipeline.BuildPlayer(new[] {scene}, output, buildTarget, BuildOptions.Development);
        if (report.summary.result != UnityEditor.Build.Reporting.BuildResult.Succeeded)
            throw new InvalidOperationException($"Unity build failed: {report.summary.result}");
        File.WriteAllText(Path.Combine(Path.GetDirectoryName(output), "dots-build-info.txt"),
            $"profile={profile}\nmeshes={meshes.Count}\nmaterials={materials.Count}\nnpc_vertices={vat.vertices}\nnpc_walk_frames={vat.walk}\nnpc_run_frames={vat.run}\nsrp_batcher=true\n");
    }

    private static int Index<T>(List<T> list, T item)
    {
        var i = list.IndexOf(item);
        if (i >= 0) return i;
        list.Add(item);
        return list.Count - 1;
    }

    private static DotsBenchData.Kind FromLodGroup(string name, GameObject prefab, bool skipFirst, List<Mesh> meshes, List<Material> materials)
    {
        var instance = (GameObject)PrefabUtility.InstantiatePrefab(prefab);
        var group = instance.GetComponent<LODGroup>();
        var all = group.GetLODs();
        var kind = new DotsBenchData.Kind { name = name, size = group.size, reference = group.localReferencePoint, child = Matrix4x4.identity };
        var levels = new List<DotsBenchData.Level>();
        for (var i = skipFirst ? 1 : 0; i < all.Length; i++)
        {
            var renderer = all[i].renderers.OfType<MeshRenderer>().FirstOrDefault(r => r.GetComponent<MeshFilter>()?.sharedMesh != null);
            if (renderer == null) throw new InvalidOperationException($"{name}: LOD {i} has no mesh renderer.");
            if (renderer.sharedMaterials.Length != 1) throw new InvalidOperationException($"{name}: LOD {i} uses {renderer.sharedMaterials.Length} materials; the DOTS port handles one.");
            var matrix = instance.transform.worldToLocalMatrix * renderer.transform.localToWorldMatrix;
            if (i == (skipFirst ? 1 : 0)) kind.child = matrix;
            levels.Add(new DotsBenchData.Level
            {
                threshold = all[i].screenRelativeTransitionHeight,
                mesh = Index(meshes, renderer.GetComponent<MeshFilter>().sharedMesh),
                material = Index(materials, renderer.sharedMaterial),
            });
        }
        kind.levels = levels.ToArray();
        UnityEngine.Object.DestroyImmediate(instance);
        return kind;
    }

    private static (DotsBenchData.Kind kind, int walk, int run, int vertices, float motion) BakeVat(GameObject prefab, List<Mesh> meshes, List<Material> materials)
    {
        var go = (GameObject)PrefabUtility.InstantiatePrefab(prefab);
        var smr = go.GetComponentInChildren<SkinnedMeshRenderer>();
        var animation = go.GetComponent<Animation>();
        var source = smr.sharedMesh;
        var count = source.vertexCount;
        var clips = new[] {animation.GetClip("Walk"), animation.GetClip("Run")};
        if (clips.Any(c => c == null)) throw new InvalidOperationException("NPC without Walk/Run clips.");
        var frames = clips.Select(c => Mathf.Max(2, Mathf.RoundToInt(c.length * VatFps))).ToArray();
        long texels = (long)(frames[0] + frames[1]) * count;
        var height = (int)((texels + VatWidth - 1) / VatWidth);
        if (height > 16384) throw new InvalidOperationException($"VAT too large: {texels} texels.");
        var pixels = new Color[VatWidth * height];
        var bounds = new Bounds();
        var first = true;
        var baked = new Mesh();
        var written = 0;
        for (var c = 0; c < 2; c++)
            for (var f = 0; f < frames[c]; f++)
            {
                clips[c].SampleAnimation(go, f / (float)frames[c] * clips[c].length);
                smr.BakeMesh(baked, false);
                var vertices = baked.vertices;
                for (var v = 0; v < count; v++)
                {
                    var p = vertices[v];
                    pixels[written++] = new Color(p.x, p.y, p.z, 1);
                    if (first) { bounds = new Bounds(p, Vector3.zero); first = false; } else bounds.Encapsulate(p);
                }
            }
        // Animation guard: the Walk frame 0 and its middle frame must differ, otherwise the crowd would be static and its cost would not be an animated cost.
        float motion = 0;
        var mid = frames[0] / 2;
        for (var v = 0; v < count; v++)
        {
            var a = pixels[v];
            var b = pixels[mid * count + v];
            motion = Mathf.Max(motion, Vector3.Distance(new Vector3(a.r, a.g, a.b), new Vector3(b.r, b.g, b.b)));
        }
        if (motion <= 1e-5f) throw new InvalidOperationException("NPC VAT has no motion: Walk frames are identical.");
        bounds.Expand(bounds.size * .05f);
        var texture = new Texture2D(VatWidth, height, TextureFormat.RGBAHalf, false, true) {filterMode = FilterMode.Point, wrapMode = TextureWrapMode.Clamp, name = "NPC VAT"};
        texture.SetPixels(pixels);
        texture.Apply(false, true);
        AssetDatabase.CreateAsset(texture, $"{Root}/NpcVat.asset");

        // Copy of the NPC mesh without bone weights; the vertex index travels in UV1 and the bounds cover every baked frame (needed for correct culling).
        var mesh = new Mesh {name = "NPC VAT mesh", indexFormat = count > 65535 ? UnityEngine.Rendering.IndexFormat.UInt32 : UnityEngine.Rendering.IndexFormat.UInt16};
        mesh.vertices = source.vertices;
        mesh.normals = source.normals;
        mesh.uv = source.uv;
        mesh.uv2 = Enumerable.Range(0, count).Select(i => new Vector2(i, 0)).ToArray();
        mesh.subMeshCount = source.subMeshCount;
        for (var s = 0; s < source.subMeshCount; s++) mesh.SetTriangles(source.GetTriangles(s), s);
        mesh.bounds = bounds;
        mesh.UploadMeshData(true);
        AssetDatabase.CreateAsset(mesh, $"{Root}/NpcVatMesh.asset");

        var original = smr.sharedMaterial;
        var material = new Material(Shader.Find("AssetForge/VatNpc")) {name = "NPC VAT material"};
        material.SetTexture("_VatTex", texture);
        material.SetVector("_VatInfo", new Vector4(count, frames[0], frames[1], VatFps));
        material.SetFloat("_VatWidth", VatWidth);
        material.SetTexture("_BaseMap", original.HasProperty("_BaseMap") ? original.GetTexture("_BaseMap") : original.mainTexture);
        material.SetColor("_BaseColor", original.HasProperty("_BaseColor") ? original.GetColor("_BaseColor") : original.color);
        AssetDatabase.CreateAsset(material, $"{Root}/NpcVat.mat");

        // Same quantity the GameObject benchmark gives the NPC: a single-level LODGroup (cull below 1.2 % of the screen) with bounds from the skinned renderer.
        var lods = go.AddComponent<LODGroup>();
        lods.SetLODs(new[] {new LOD(.012f, new Renderer[] {smr})});
        lods.RecalculateBounds();
        var kind = new DotsBenchData.Kind
        {
            name = "npc", size = lods.size, reference = lods.localReferencePoint,
            child = go.transform.worldToLocalMatrix * smr.transform.localToWorldMatrix,
            levels = new[] {new DotsBenchData.Level {threshold = .012f, mesh = Index(meshes, mesh), material = Index(materials, material)}},
        };
        UnityEngine.Object.DestroyImmediate(go);
        return (kind, frames[0], frames[1], count, motion);
    }

    private static T LoadOrCreate<T>(string path) where T : ScriptableObject
    {
        var asset = AssetDatabase.LoadAssetAtPath<T>(path);
        if (asset != null) return asset;
        asset = ScriptableObject.CreateInstance<T>();
        AssetDatabase.CreateAsset(asset, path);
        return asset;
    }
}
