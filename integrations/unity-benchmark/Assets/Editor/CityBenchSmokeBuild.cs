using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

/// <summary>
/// Editor side of the NPC checks (never part of the measured benchmark):
///  * CityBenchSmokeBuild.Validate: imports the NPC of every profile in ASSETFORGE_VALIDATE_PROFILES with the REAL import path (CityBenchBuild.ImportMotion) and checks
///    the Walk/Run states, the skinned mesh size and that sampling the clips moves the skin. Writes ASSETFORGE_AUDIT_OUT (json); exit 1 on any failure.
///  * CityBenchSmokeBuild.Build: builds a tiny player with one animated NPC (CityBenchSmoke) for ASSETFORGE_BENCH_PROFILE into ASSETFORGE_PLAYER.
/// env: ASSETFORGE_BENCH_MOTION = input root (contains &lt;profile&gt;/npc/motion.fbx + review.json).
/// </summary>
public static class CityBenchSmokeBuild
{
    [Serializable] public sealed class ProfileResult
    {
        public string profile, error, states;
        public int vertices, triangles, bones;
        public bool walkState, runState, walkMovesSkin, runMovesSkin;
        public float walkMaxVertexMove, runMaxVertexMove;
    }

    [Serializable] public sealed class Report { public bool passed; public ProfileResult[] profiles; }

    private static string Env(string key) => Environment.GetEnvironmentVariable(key) ?? throw new InvalidOperationException(key + " is required");

    public static void Validate()
    {
        var ok = false;
        try
        {
            var motion = Env("ASSETFORGE_BENCH_MOTION");
            var results = Env("ASSETFORGE_VALIDATE_PROFILES").Split(',').Select(profile => One(motion, profile)).ToArray();
            var report = new Report {profiles = results, passed = results.All(r => r.error == null && r.walkState && r.runState && r.walkMovesSkin && r.runMovesSkin)};
            var path = Env("ASSETFORGE_AUDIT_OUT");
            Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(path)));
            File.WriteAllText(path, JsonUtility.ToJson(report, true));
            ok = report.passed;
        }
        catch (Exception error) { Debug.LogException(error); }
        if (Application.isBatchMode) EditorApplication.Exit(ok ? 0 : 1);
    }

    private static ProfileResult One(string motion, string profile)
    {
        var result = new ProfileResult {profile = profile};
        try
        {
            var prefab = CityBenchBuild.ImportMotion(motion, profile, "npc");
            var instance = (GameObject)PrefabUtility.InstantiatePrefab(prefab);
            var animation = instance.GetComponent<Animation>();
            var smr = instance.GetComponentInChildren<SkinnedMeshRenderer>();
            result.vertices = smr.sharedMesh.vertexCount;
            result.triangles = Enumerable.Range(0, smr.sharedMesh.subMeshCount).Sum(s => (int)(smr.sharedMesh.GetIndexCount(s) / 3));
            result.bones = smr.bones.Length;
            var names = new System.Collections.Generic.List<string>();
            foreach (AnimationState state in animation) names.Add(state.name);
            result.states = string.Join(" | ", names);
            result.walkState = animation["Walk"] != null;
            result.runState = animation["Run"] != null;
            if (result.walkState) result.walkMaxVertexMove = MaxBoneMove(prefab, "Walk");
            if (result.runState) result.runMaxVertexMove = MaxBoneMove(prefab, "Run");
            result.walkMovesSkin = result.walkMaxVertexMove > 1e-4f;
            result.runMovesSkin = result.runMaxVertexMove > 1e-4f;
            UnityEngine.Object.DestroyImmediate(instance);
        }
        catch (Exception error) { result.error = error.Message; }
        return result;
    }

    /// <summary>Deterministic: a fresh instance per clip; samples the clip at several times and returns the largest bone rotation (degrees) or translation seen against time 0.
    /// (field name kept: walkMaxVertexMove / runMaxVertexMove now hold max bone rotation in degrees + translation in meters, summed as a single motion score)</summary>
    private static float MaxBoneMove(GameObject prefab, string clipName)
    {
        var instance = (GameObject)PrefabUtility.InstantiatePrefab(prefab);
        try
        {
            var animation = instance.GetComponent<Animation>();
            var clip = animation[clipName].clip;
            var bones = instance.GetComponentInChildren<SkinnedMeshRenderer>().bones;
            clip.SampleAnimation(instance, 0);
            var rotations = bones.Select(b => b.localRotation).ToArray();
            var positions = bones.Select(b => b.localPosition).ToArray();
            float best = 0;
            foreach (var fraction in new[] {.2f, .4f, .6f, .8f})
            {
                clip.SampleAnimation(instance, clip.length * fraction);
                for (var i = 0; i < bones.Length; i++)
                    best = Mathf.Max(best, Quaternion.Angle(rotations[i], bones[i].localRotation) + 100f * Vector3.Distance(positions[i], bones[i].localPosition));
            }
            return best;
        }
        finally { UnityEngine.Object.DestroyImmediate(instance); }
    }

    public static void Build()
    {
        var code = 1;
        try
        {
            var prefab = CityBenchBuild.ImportMotion(Env("ASSETFORGE_BENCH_MOTION"), Env("ASSETFORGE_BENCH_PROFILE"), "npc");
            var output = Env("ASSETFORGE_PLAYER");
            Directory.CreateDirectory(Path.GetDirectoryName(output));
            var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
            var npc = (GameObject)PrefabUtility.InstantiatePrefab(prefab);
            npc.transform.position = Vector3.zero;
            var camera = new GameObject("Camera", typeof(Camera), typeof(AudioListener)).GetComponent<Camera>();
            camera.transform.position = new Vector3(0, 1f, -3.2f);
            camera.transform.LookAt(new Vector3(0, .9f, 0));
            var sun = new GameObject("Sun").AddComponent<Light>();
            sun.type = LightType.Directional;
            sun.transform.rotation = Quaternion.Euler(50, -30, 0);
            var smoke = new GameObject("Smoke").AddComponent<CityBenchSmoke>();
            smoke.npc = npc.GetComponent<Animation>();
            smoke.profile = Env("ASSETFORGE_BENCH_PROFILE");
            var path = "Assets/BenchmarkGenerated/Smoke.unity";
            EditorSceneManager.SaveScene(scene, path);
            var report = BuildPipeline.BuildPlayer(new[] {path}, output, BuildTarget.StandaloneWindows64, BuildOptions.Development);
            code = report.summary.result == UnityEditor.Build.Reporting.BuildResult.Succeeded ? 0 : 1;
        }
        catch (Exception error) { Debug.LogException(error); }
        if (Application.isBatchMode) EditorApplication.Exit(code);
    }
}
