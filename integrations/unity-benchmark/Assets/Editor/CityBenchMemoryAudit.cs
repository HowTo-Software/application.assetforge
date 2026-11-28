using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Profiling;
using UnityEngine.Rendering;

/// <summary>
/// Static memory audit of the generated benchmark scenes (Editor only, read-only: it opens scenes but never saves them and never touches the player build).
/// Answers: are meshes / materials / textures duplicated per instance, do shared* references hold, do meshes and textures keep a CPU copy (Read/Write),
/// how heavy are the animated NPCs, and what do GameObjects and components cost? Numbers are Editor-side estimates (Profiler.GetRuntimeMemorySizeLong and
/// vertex/index buffer sizes), NOT player measurements: compare them with the player's counters in frames.csv.
///
///   Unity.exe -batchmode -nographics -projectPath &lt;project&gt; -executeMethod CityBenchMemoryAudit.Run -logFile audit.log
///   env: ASSETFORGE_AUDIT_SCENES=city-0100,city-0500   ASSETFORGE_AUDIT_OUT=&lt;file.json&gt;
/// </summary>
public static class CityBenchMemoryAudit
{
    [Serializable] public sealed class Category
    {
        public string name;
        public int instances, gameObjects, components, meshRenderers, skinnedRenderers, lodGroups, animations, materialSlots, bonesTotal, particleOrOther;
        public int uniqueMeshes, uniqueMaterials, uniqueTextures, instancedMaterialCopies, readableMeshes, readableTextures, meshFiltersWithoutSharedMesh;
        public long instanceVertices, instanceTriangles;       // sum over every renderer present in the scene (all LOD levels)
        public long uniqueMeshBytesGpu, uniqueMeshBytesIfReadable, uniqueTextureBytes, uniqueMaterialBytes;
        public int uniqueAnimationClips;
        public long clipBytes;
        public float gameObjectsPerInstance, componentsPerInstance, bonesPerSkinned, verticesPerInstance, trianglesPerInstance;
    }

    [Serializable] public sealed class SceneReport
    {
        public string scene;
        public int totalGameObjects, totalComponents, totalRenderers, totalLodGroups;
        public Category[] categories;
        public long sceneUniqueMeshBytes, sceneUniqueTextureBytes;
        public string note;
    }

    [Serializable] public sealed class Report { public string unity, profileFolder; public SceneReport[] scenes; }

    public static void Run()
    {
        try { Write(Audit()); if (Application.isBatchMode) EditorApplication.Exit(0); }
        catch (Exception error) { Debug.LogException(error); if (Application.isBatchMode) EditorApplication.Exit(1); }
    }

    private static Report Audit()
    {
        var names = (Environment.GetEnvironmentVariable("ASSETFORGE_AUDIT_SCENES") ?? "city-0100,city-0500").Split(',');
        var scenes = new List<SceneReport>();
        foreach (var name in names)
        {
            EditorSceneManager.OpenScene($"Assets/BenchmarkGenerated/{name}.unity", OpenSceneMode.Single);
            var bench = UnityEngine.Object.FindAnyObjectByType<CityBenchScene>();
            if (bench == null) throw new InvalidOperationException("CityBenchScene not found in " + name);
            var categories = new[]
            {
                Describe("building", bench.buildings.Select(b => b.transform)),
                Describe("npc", bench.npcs.Select(n => n.transform)),
                Describe("vehicle", bench.vehicles.Select(v => v.root)),
            };
            var all = UnityEngine.Object.FindObjectsByType<Transform>(FindObjectsInactive.Include, FindObjectsSortMode.None);
            scenes.Add(new SceneReport
            {
                scene = name,
                totalGameObjects = all.Length,
                totalComponents = all.Sum(t => t.GetComponents<Component>().Length),
                totalRenderers = UnityEngine.Object.FindObjectsByType<Renderer>(FindObjectsInactive.Include, FindObjectsSortMode.None).Length,
                totalLodGroups = UnityEngine.Object.FindObjectsByType<LODGroup>(FindObjectsInactive.Include, FindObjectsSortMode.None).Length,
                categories = categories,
                sceneUniqueMeshBytes = categories.Sum(c => c.uniqueMeshBytesGpu),
                sceneUniqueTextureBytes = categories.Sum(c => c.uniqueTextureBytes),
                note = "bake-only occluders are inactive at run time and excluded from the category roots",
            });
        }
        return new Report { unity = Application.unityVersion, profileFolder = Path.GetFileName(Path.GetDirectoryName(Application.dataPath)), scenes = scenes.ToArray() };
    }

    private static long MeshGpuBytes(Mesh mesh)
    {
        long bytes = 0;
        for (var stream = 0; stream < mesh.vertexBufferCount; stream++) bytes += (long)mesh.GetVertexBufferStride(stream) * mesh.vertexCount;
        for (var sub = 0; sub < mesh.subMeshCount; sub++) bytes += (long)mesh.GetIndexCount(sub) * (mesh.indexFormat == IndexFormat.UInt16 ? 2 : 4);
        return bytes;
    }

    private static Category Describe(string name, IEnumerable<Transform> roots)
    {
        var list = roots.Where(r => r != null).ToArray();
        var c = new Category { name = name, instances = list.Length };
        var meshes = new HashSet<Mesh>();
        var materials = new HashSet<Material>();
        var textures = new HashSet<Texture>();
        var clips = new HashSet<AnimationClip>();
        foreach (var root in list)
        {
            var transforms = root.GetComponentsInChildren<Transform>(true);
            c.gameObjects += transforms.Length;
            c.components += transforms.Sum(t => t.GetComponents<Component>().Length);
            c.lodGroups += root.GetComponentsInChildren<LODGroup>(true).Length;
            foreach (var animation in root.GetComponentsInChildren<Animation>(true))
            {
                c.animations++;
                foreach (AnimationState state in animation) if (state.clip != null) clips.Add(state.clip);
            }
            foreach (var renderer in root.GetComponentsInChildren<Renderer>(true))
            {
                Mesh mesh = null;
                if (renderer is SkinnedMeshRenderer skinned)
                {
                    c.skinnedRenderers++;
                    mesh = skinned.sharedMesh;
                    c.bonesTotal += skinned.bones != null ? skinned.bones.Length : 0;
                }
                else if (renderer is MeshRenderer)
                {
                    c.meshRenderers++;
                    var filter = renderer.GetComponent<MeshFilter>();
                    mesh = filter != null ? filter.sharedMesh : null;
                    if (mesh == null) c.meshFiltersWithoutSharedMesh++;
                }
                else c.particleOrOther++;
                if (mesh != null)
                {
                    meshes.Add(mesh);
                    c.instanceVertices += mesh.vertexCount;
                    for (var sub = 0; sub < mesh.subMeshCount; sub++) c.instanceTriangles += mesh.GetIndexCount(sub) / 3;
                }
                foreach (var material in renderer.sharedMaterials)
                {
                    c.materialSlots++;
                    if (material == null) continue;
                    if (material.name.EndsWith("(Instance)", StringComparison.Ordinal)) c.instancedMaterialCopies++;
                    materials.Add(material);
                    foreach (var property in material.GetTexturePropertyNames())
                    {
                        var texture = material.GetTexture(property);
                        if (texture != null) textures.Add(texture);
                    }
                }
            }
        }
        c.uniqueMeshes = meshes.Count;
        c.uniqueMaterials = materials.Count;
        c.uniqueTextures = textures.Count;
        c.uniqueAnimationClips = clips.Count;
        c.readableMeshes = meshes.Count(m => m.isReadable);
        c.readableTextures = textures.Count(t => t is Texture2D t2 && t2.isReadable);
        c.uniqueMeshBytesGpu = meshes.Sum(MeshGpuBytes);
        c.uniqueMeshBytesIfReadable = meshes.Where(m => m.isReadable).Sum(MeshGpuBytes);   // a Read/Write mesh keeps this much AGAIN in CPU memory in the player
        c.uniqueTextureBytes = textures.Sum(t => Profiler.GetRuntimeMemorySizeLong(t));
        c.uniqueMaterialBytes = materials.Sum(m => Profiler.GetRuntimeMemorySizeLong(m));
        c.clipBytes = clips.Sum(clip => Profiler.GetRuntimeMemorySizeLong(clip));
        var n = Math.Max(1, c.instances);
        c.gameObjectsPerInstance = (float)c.gameObjects / n;
        c.componentsPerInstance = (float)c.components / n;
        c.bonesPerSkinned = c.skinnedRenderers > 0 ? (float)c.bonesTotal / c.skinnedRenderers : 0;
        c.verticesPerInstance = (float)c.instanceVertices / n;
        c.trianglesPerInstance = (float)c.instanceTriangles / n;
        return c;
    }

    private static void Write(Report report)
    {
        var path = Environment.GetEnvironmentVariable("ASSETFORGE_AUDIT_OUT");
        if (string.IsNullOrEmpty(path)) throw new InvalidOperationException("ASSETFORGE_AUDIT_OUT is required");
        Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(path)));
        File.WriteAllText(path, JsonUtility.ToJson(report, true));
    }
}
