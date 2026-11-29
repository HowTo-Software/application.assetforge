using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using Unity.Collections;
using Unity.Entities;
using Unity.Mathematics;
using Unity.Profiling;
using Unity.Rendering;
using Unity.Transforms;
using UnityEngine;
using UnityEngine.Profiling;
using UnityEngine.Rendering;
using UnityEngine.SceneManagement;

/// <summary>
/// DOTS / ECS + Entities Graphics counterpart of CityBench (the GameObject benchmark). It reproduces the same city layout, camera path, scenarios, warm-up (120 frames),
/// sample window (600 frames) and CSV schema, so the two architectures can be compared with the same tooling. Methodological differences are listed in
/// integrations/unity-dots-benchmark/README.md and in RESULTS-DOTS.md; the original benchmark is NOT modified by this component.
/// Modes: native (fov 44, dynamic LOD), no-lods (forced LOD0), narrow-frustum (fov 28). `instancing` and `occlusion` do not exist in this architecture (Entities Graphics
/// always batches through BatchRendererGroup; there is no Umbra occlusion) and are skipped.
/// </summary>
public sealed class DotsBench : MonoBehaviour
{
    public DotsBenchData data;
    private EntityManager em;
    private Entity viewEntity;
    private Camera view;
    private float span;
    private readonly List<(Vector3 pos, int kind)> placed = new();

    private IEnumerator Start()
    {
        if (SystemInfo.graphicsDeviceType == GraphicsDeviceType.Null) { Debug.LogError("A graphics device is required."); Application.Quit(1); yield break; }
        QualitySettings.vSyncCount = 0;
        Application.targetFrameRate = -1;
        DontDestroyOnLoad(gameObject);
        var path = Environment.GetEnvironmentVariable("ASSETFORGE_BENCH_OUTPUT") ?? Application.persistentDataPath;
        Directory.CreateDirectory(path);
        var modes = (Environment.GetEnvironmentVariable("ASSETFORGE_BENCH_MODES") ?? "native,no-lods,narrow-frustum").Split(',')
            .Where(m => m == "native" || m == "no-lods" || m == "narrow-frustum").ToArray();   // instancing / occlusion: not applicable to Entities Graphics
        var only = Environment.GetEnvironmentVariable("ASSETFORGE_BENCH_SCENES")?.Split(',');
        if (modes.Length == 0 || (only != null && only.Any(name => !data.scenarios.Any(item => item.name == name)))) { Debug.LogError("Invalid benchmark cases."); Application.Quit(1); yield break; }

        var world = World.DefaultGameObjectInjectionWorld;
        if (world == null) { Debug.LogError("No default ECS world."); Application.Quit(1); yield break; }
        em = world.EntityManager;
        var profile = data.profile + "-dots";
        File.WriteAllText(Path.Combine(path, "environment.txt"),
            $"{Application.unityVersion}\n{SystemInfo.graphicsDeviceName}\n{SystemInfo.graphicsDeviceType}\n{SystemInfo.processorType}\n{Screen.width}x{Screen.height}\n{profile}\n" +
            $"{SystemInfo.systemMemorySize}\n{SystemInfo.graphicsMemorySize}\narchitecture=dots-ecs-entities-graphics\n");
        using var draws = ProfilerRecorder.StartNew(ProfilerCategory.Render, "Draw Calls Count");
        using var batches = ProfilerRecorder.StartNew(ProfilerCategory.Render, "Batches Count");
        using var instanced = ProfilerRecorder.StartNew(ProfilerCategory.Render, "Instanced Batched Draw Calls Count");
        using var triangles = ProfilerRecorder.StartNew(ProfilerCategory.Render, "Triangles Count");
        using var memory = ProfilerRecorder.StartNew(ProfilerCategory.Memory, "Total Used Memory");
        using var textures = ProfilerRecorder.StartNew(ProfilerCategory.Memory, "Texture Memory");
        using var csv = new StreamWriter(Path.Combine(path, "frames.csv"));
        csv.WriteLine("profile,scenario,mode,instances,frame,frame_ms,draw_calls,batches,instanced_draw_calls,rendered_triangles,unity_used_bytes,process_rss_bytes,gfx_driver_bytes,texture_bytes");
        using var probes = new StreamWriter(Path.Combine(path, "scenes.csv"));
        probes.WriteLine("profile,scenario,mode,instances,frustum_inside,frustum_outside,occlusion_data_bytes,animated_npcs,moving_vehicles,start_utc,end_utc");
        using var process = System.Diagnostics.Process.GetCurrentProcess();
        var end = new WaitForEndOfFrame();
        var samples = new List<string>(600);
        CreateSingletons();
        foreach (var scenario in data.scenarios)
        foreach (var mode in modes)
        {
            if (only != null && !only.Contains(scenario.name)) continue;
            var sw = System.Diagnostics.Stopwatch.StartNew();
            Spawn(scenario);
            Debug.Log($"[dots] spawned {placed.Count} entities for {scenario.name} in {sw.ElapsedMilliseconds} ms (not part of the measurement)");
            var total = scenario.buildings + scenario.npcs + scenario.vehicles;
            Configure(mode);
            Step(.5f);
            var within = FrustumCount();
            const int warmup = 120, frames = 600;
            samples.Clear();
            DateTimeOffset start = default;
            for (var frame = -warmup; frame < frames; frame++)
            {
                Step(Mathf.Repeat((float)frame / frames, 1));
                if (frame == 0) start = DateTimeOffset.UtcNow;
                yield return end;
                if (frame < 0) continue;
                var rss = "";
                var driver = "";
                if (frame % 30 == 0)
                {
                    process.Refresh();
                    rss = Positive(process.WorkingSet64);
                    driver = Positive(Profiler.GetAllocatedMemoryForGraphicsDriver());
                }
                samples.Add(FormattableString.Invariant(
                    $"{profile},{scenario.name},{mode},{total},{frame},{Time.unscaledDeltaTime * 1000:F4},{Metric(draws)},{Metric(batches)},{Metric(instanced)},{Metric(triangles)},{Metric(memory)},{rss},{driver},{Metric(textures)}"));
            }
            probes.WriteLine($"{profile},{scenario.name},{mode},{total},{within},{total - within},0,{scenario.npcs},{scenario.vehicles},{start:O},{DateTimeOffset.UtcNow:O}");
            probes.Flush();
            foreach (var line in samples) csv.WriteLine(line);
            csv.Flush();
            em.DestroyEntity(em.CreateEntityQuery(typeof(LodItem)));
            yield return null;
        }
        File.WriteAllText(Path.Combine(path, "complete.txt"), "complete\n");
        Application.Quit(0);
    }

    private void CreateSingletons()
    {
        var builder = new BlobBuilder(Allocator.Temp);
        ref var root = ref builder.ConstructRoot<LodTableBlob>();
        var start = builder.Allocate(ref root.start, data.kinds.Length);
        var count = builder.Allocate(ref root.count, data.kinds.Length);
        var all = new List<LodLevel>();
        for (var k = 0; k < data.kinds.Length; k++)
        {
            start[k] = all.Count;
            count[k] = data.kinds[k].levels.Length;
            all.AddRange(data.kinds[k].levels.Select(l => new LodLevel { threshold = l.threshold, mesh = l.mesh, material = l.material }));
        }
        var levels = builder.Allocate(ref root.levels, all.Count);
        for (var i = 0; i < all.Count; i++) levels[i] = all[i];
        var blob = builder.CreateBlobAssetReference<LodTableBlob>(Allocator.Persistent);
        builder.Dispose();
        viewEntity = em.CreateEntity(typeof(CityView), typeof(LodTable));
        em.SetComponentData(viewEntity, new LodTable { value = blob });
        view = new GameObject("City camera", typeof(Camera), typeof(AudioListener)).GetComponent<Camera>();
        view.nearClipPlane = .3f;
        var sun = new GameObject("Sun").AddComponent<Light>();
        sun.type = LightType.Directional;
        sun.shadows = LightShadows.None;
        sun.transform.rotation = Quaternion.Euler(50, -30, 0);
        var plane = GameObject.CreatePrimitive(PrimitiveType.Plane);
        plane.name = "City ground";
        Destroy(plane.GetComponent<Collider>());
        plane.GetComponent<MeshRenderer>().sharedMaterial = data.ground;
        plane.tag = "Untagged";
        ground = plane.transform;
    }

    private Transform ground;

    private static Vector3 Parcel(int i, int side, float spacing) => new((i % side - (side - 1) * .5f) * spacing, 0, (i / side - (side - 1) * .5f) * spacing);

    private Entity Prototype(int kindIndex, RenderMeshArray array)
    {
        var kind = data.kinds[kindIndex];
        var first = kind.levels[0];
        var e = em.CreateEntity(typeof(LocalToWorld), typeof(LodItem));
        var desc = new RenderMeshDescription(ShadowCastingMode.Off, false, MotionVectorGenerationMode.ForceNoMotion);
        RenderMeshUtility.AddComponents(e, em, desc, array, MaterialMeshInfo.FromRenderMeshArrayIndices(first.material, first.mesh));
        em.SetComponentData(e, new LodItem { kind = kindIndex, size = kind.size, reference = kind.reference, current = -2 });
        if (kindIndex == 1) em.AddComponent<VehicleMotion>(e);
        em.AddComponent<Prefab>(e);
        return e;
    }

    private void Spawn(DotsBenchData.Scenario s)
    {
        placed.Clear();
        var array = new RenderMeshArray(data.materials, data.meshes);
        var side = Mathf.CeilToInt(Mathf.Sqrt(s.buildings));
        var parcel = Mathf.Max(8, data.kinds[0].size * 1.15f);
        span = side * parcel;
        view.farClipPlane = Mathf.Max(250, span * 3.5f);
        ground.localScale = Vector3.one * span * .16f;
        for (var kind = 0; kind < 3; kind++)
        {
            var count = kind == 0 ? s.buildings : kind == 1 ? s.vehicles : s.npcs;
            var proto = Prototype(kind, array);
            var items = em.Instantiate(proto, count, Allocator.Temp);
            var child = (float4x4)data.kinds[kind].child;
            for (var i = 0; i < count; i++)
            {
                Vector3 pos;
                float heading;
                if (kind == 0) { pos = Parcel(i, side, parcel); heading = i * 90; }
                else if (kind == 2) { pos = Parcel(i % s.buildings, side, parcel) + new Vector3(parcel * .37f, 0, ((i % 3) - 1) * 2f); heading = i * 67; }
                else { pos = Parcel(i % s.buildings, side, parcel) + new Vector3(parcel * .49f, 0, parcel * .47f); heading = 0; }
                var rotation = quaternion.Euler(0, math.radians(heading), 0);
                em.SetComponentData(items[i], new LocalToWorld { Value = math.mul(float4x4.TRS(pos, rotation, new float3(1)), child) });
                if (kind == 1) em.SetComponentData(items[i], new VehicleMotion { origin = pos, index = i, child = child });
                placed.Add((pos, kind));
            }
            items.Dispose();
            em.DestroyEntity(proto);
        }
    }

    private int forced = -1;

    private void Configure(string mode)
    {
        view.fieldOfView = mode == "narrow-frustum" ? 28 : 44;
        forced = mode == "no-lods" ? 0 : -1;
    }

    private void Step(float phase)
    {
        var angle = phase * Mathf.PI * 2;
        var zoom = Mathf.Lerp(Mathf.Max(72, span * .76f), 21, (1 - Mathf.Cos(angle)) * .5f);
        var target = new Vector3(Mathf.Sin(angle) * span * .16f, 1, Mathf.Sin(angle * 2) * span * .15f);
        view.transform.position = target + Quaternion.Euler(0, 30 + Mathf.Sin(angle) * 37, 0) * new Vector3(0, zoom * .73f, -zoom);
        view.transform.LookAt(target);
        em.SetComponentData(viewEntity, new CityView
        {
            position = view.transform.position,
            tanHalfFov = Mathf.Tan(view.fieldOfView * .5f * Mathf.Deg2Rad),
            forcedLod = forced,
            angle = angle,
        });
    }

    /// <summary>Same quantity as the GameObject benchmark (objects inside the frustum) but approximated with a per-kind bounding box (size x size x size around the reference point).</summary>
    private int FrustumCount()
    {
        var planes = GeometryUtility.CalculateFrustumPlanes(view);
        var count = 0;
        foreach (var (pos, kind) in placed)
        {
            var k = data.kinds[kind];
            if (GeometryUtility.TestPlanesAABB(planes, new Bounds(pos + k.reference, Vector3.one * k.size))) count++;
        }
        return count;
    }

    private static string Metric(ProfilerRecorder value) => value.Valid && value.Count > 0 ? value.LastValue.ToString(CultureInfo.InvariantCulture) : "";
    private static string Positive(long value) => value > 0 ? value.ToString(CultureInfo.InvariantCulture) : "";
}
