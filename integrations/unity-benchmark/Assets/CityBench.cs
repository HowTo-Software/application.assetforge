using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using Unity.Profiling;
using UnityEngine;
using UnityEngine.Profiling;
using UnityEngine.Rendering;
using UnityEngine.SceneManagement;

public sealed class CityBench : MonoBehaviour
{
    [Serializable] public sealed class Scenario
    {
        public string name;
        public int buildings, npcs, vehicles;
    }

    [Serializable] public sealed class ScenarioFile { public Scenario[] cases; }
    public Scenario[] scenarios;
    public string profile;

    private IEnumerator Start()
    {
        if (SystemInfo.graphicsDeviceType == GraphicsDeviceType.Null)
        {
            Debug.LogError("A graphics device is required.");
            Application.Quit(1);
            yield break;
        }
        QualitySettings.vSyncCount = 0;
        Application.targetFrameRate = -1;
        DontDestroyOnLoad(gameObject);
        var path = Environment.GetEnvironmentVariable("ASSETFORGE_BENCH_OUTPUT") ?? Application.persistentDataPath;
        Directory.CreateDirectory(path);
        var modes = (Environment.GetEnvironmentVariable("ASSETFORGE_BENCH_MODES") ??
            "native,no-lods,instancing,occlusion,narrow-frustum").Split(',');
        var only = Environment.GetEnvironmentVariable("ASSETFORGE_BENCH_SCENES")?.Split(',');
        if (modes.Any(mode => mode != "native" && mode != "no-lods" && mode != "instancing" &&
            mode != "occlusion" && mode != "narrow-frustum") ||
            (only != null && only.Any(name => !scenarios.Any(item => item.name == name))) ||
            (modes.Contains("instancing") && !SystemInfo.supportsInstancing))
        {
            Debug.LogError("Invalid benchmark cases or missing hardware instancing support.");
            Application.Quit(1);
            yield break;
        }

        File.WriteAllText(Path.Combine(path, "environment.txt"),
            $"{Application.unityVersion}\n{SystemInfo.graphicsDeviceName}\n{SystemInfo.graphicsDeviceType}\n" +
            $"{SystemInfo.processorType}\n{Screen.width}x{Screen.height}\n{profile}\n" +
            $"{SystemInfo.systemMemorySize}\n{SystemInfo.graphicsMemorySize}\n");
        using var draws = ProfilerRecorder.StartNew(ProfilerCategory.Render, "Draw Calls Count");
        using var batches = ProfilerRecorder.StartNew(ProfilerCategory.Render, "Batches Count");
        using var instanced = ProfilerRecorder.StartNew(ProfilerCategory.Render, "Instanced Batched Draw Calls Count");
        using var triangles = ProfilerRecorder.StartNew(ProfilerCategory.Render, "Triangles Count");
        using var memory = ProfilerRecorder.StartNew(ProfilerCategory.Memory, "Total Used Memory");
        using var textures = ProfilerRecorder.StartNew(ProfilerCategory.Memory, "Texture Memory");
        using var csv = new StreamWriter(Path.Combine(path, "frames.csv"));
        csv.WriteLine("profile,scenario,mode,instances,frame,frame_ms,draw_calls,batches,instanced_draw_calls," +
            "rendered_triangles,unity_used_bytes,process_rss_bytes,gfx_driver_bytes,texture_bytes");
        using var probes = new StreamWriter(Path.Combine(path, "scenes.csv"));
        probes.WriteLine("profile,scenario,mode,instances,frustum_inside,frustum_outside,occlusion_data_bytes,animated_npcs,moving_vehicles,start_utc,end_utc");
        using var process = System.Diagnostics.Process.GetCurrentProcess();
        var end = new WaitForEndOfFrame();
        var samples = new List<string>(600);
        foreach (var scenario in scenarios)
        foreach (var mode in modes)
        {
            if (only != null && !only.Contains(scenario.name)) continue;
            yield return SceneManager.LoadSceneAsync(scenario.name, LoadSceneMode.Single);
            var scene = FindFirstObjectByType<CityBenchScene>();
            if (scene == null || (mode == "occlusion" && scene.occlusionBytes <= 0))
            {
                Debug.LogError($"Missing scene or occlusion bake for {scenario.name}");
                Application.Quit(1);
                yield break;
            }
            var total = scenario.buildings + scenario.npcs + scenario.vehicles;
            scene.Configure(mode);
            scene.Step(.5f);
            var within = scene.FrustumCount();
            const int warmup = 120, frames = 600;
            samples.Clear();
            DateTimeOffset start = default;
            for (var frame = -warmup; frame < frames; frame++)
            {
                scene.Step(Mathf.Repeat((float)frame / frames, 1));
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
            probes.WriteLine($"{profile},{scenario.name},{mode},{total},{within},{total - within}," +
                $"{scene.occlusionBytes},{scene.npcs.Length},{scene.vehicles.Length},{start:O},{DateTimeOffset.UtcNow:O}");
            probes.Flush();
            foreach (var line in samples) csv.WriteLine(line);
            csv.Flush();
        }
        File.WriteAllText(Path.Combine(path, "complete.txt"), "complete\n");
        Application.Quit(0);
    }

    private static string Metric(ProfilerRecorder value) => value.Valid && value.Count > 0
        ? value.LastValue.ToString(CultureInfo.InvariantCulture) : "";
    private static string Positive(long value) => value > 0 ? value.ToString(CultureInfo.InvariantCulture) : "";
}
