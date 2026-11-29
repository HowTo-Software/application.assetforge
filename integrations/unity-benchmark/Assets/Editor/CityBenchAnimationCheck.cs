using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

/// <summary>
/// Read-only check that the NPC animation clips really move the skin in the generated scenes (Editor only, no save).
/// For the first NPC of each scene: samples the Walk and Run clips at two times and measures the mean displacement of the baked skinned vertices.
/// A zero displacement means the clip does not drive the mesh, so any NPC cost measured would be a static-mesh cost, not an animated one.
///
///   Unity.exe -batchmode -nographics -projectPath &lt;project&gt; -executeMethod CityBenchAnimationCheck.Run -logFile check.log
///   env: ASSETFORGE_AUDIT_SCENES=city-0100   ASSETFORGE_AUDIT_OUT=&lt;file.json&gt;
/// Exit code 1 when any clip produces no motion or a clip is missing.
/// </summary>
public static class CityBenchAnimationCheck
{
    [Serializable] public sealed class ClipResult { public string clip; public float length; public float meanDisplacement, maxDisplacement; public bool moves; }
    [Serializable] public sealed class SceneResult { public string scene; public int npcs; public ClipResult[] clips; public string error; }
    [Serializable] public sealed class Report { public string unity; public bool allMove; public SceneResult[] scenes; }

    public static void Run()
    {
        var ok = false;
        try
        {
            var report = Check();
            var path = Environment.GetEnvironmentVariable("ASSETFORGE_AUDIT_OUT") ?? "animation-check.json";
            Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(path)));
            File.WriteAllText(path, JsonUtility.ToJson(report, true));
            ok = report.allMove;
            Debug.Log("ANIMATION_CHECK allMove=" + report.allMove);
        }
        catch (Exception error) { Debug.LogException(error); }
        if (Application.isBatchMode) EditorApplication.Exit(ok ? 0 : 1);
    }

    private static Report Check()
    {
        var names = (Environment.GetEnvironmentVariable("ASSETFORGE_AUDIT_SCENES") ?? "city-0100").Split(',');
        var report = new Report { unity = Application.unityVersion, allMove = true, scenes = new SceneResult[names.Length] };
        for (var s = 0; s < names.Length; s++)
        {
            var result = new SceneResult { scene = names[s] };
            report.scenes[s] = result;
            try
            {
                EditorSceneManager.OpenScene($"Assets/BenchmarkGenerated/{names[s]}.unity", OpenSceneMode.Single);
                var bench = UnityEngine.Object.FindAnyObjectByType<CityBenchScene>();
                result.npcs = bench.npcs.Length;
                var animation = bench.npcs[0];
                var smr = animation.GetComponentInChildren<SkinnedMeshRenderer>();
                result.clips = new[] {"Walk", "Run"}.Select(name => MeasureClip(animation, smr, name)).ToArray();
                foreach (var clip in result.clips) if (!clip.moves) report.allMove = false;
            }
            catch (Exception error)
            {
                result.error = error.Message;
                report.allMove = false;
            }
        }
        return report;
    }

    /// <summary>Deterministic: samples the clip at several times and measures the largest bone rotation (degrees) and translation against time 0.
    /// (BakeMesh right after SampleAnimation in the same Editor frame was found unreliable, so bone transforms are used.)</summary>
    private static ClipResult MeasureClip(Animation animation, SkinnedMeshRenderer smr, string name)
    {
        var state = animation[name];
        if (state == null || state.clip == null) return new ClipResult { clip = name, moves = false };
        var clip = state.clip;
        var bones = smr.bones;
        clip.SampleAnimation(animation.gameObject, 0);
        var rotations = bones.Select(b => b.localRotation).ToArray();
        var positions = bones.Select(b => b.localPosition).ToArray();
        float maxAngle = 0, maxTravel = 0, sumAngle = 0;
        var samples = 0;
        foreach (var fraction in new[] {.2f, .4f, .6f, .8f})
        {
            clip.SampleAnimation(animation.gameObject, clip.length * fraction);
            for (var i = 0; i < bones.Length; i++)
            {
                var angle = Quaternion.Angle(rotations[i], bones[i].localRotation);
                maxAngle = Mathf.Max(maxAngle, angle);
                sumAngle += angle;
                samples++;
                maxTravel = Mathf.Max(maxTravel, Vector3.Distance(positions[i], bones[i].localPosition));
            }
        }
        // meanDisplacement = mean bone rotation in degrees; maxDisplacement = max bone rotation in degrees
        return new ClipResult { clip = name, length = clip.length, meanDisplacement = samples > 0 ? sumAngle / samples : 0, maxDisplacement = maxAngle, moves = maxAngle > 1f || maxTravel > 1e-3f };
    }
}
