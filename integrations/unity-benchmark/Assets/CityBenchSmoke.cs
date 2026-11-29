using System;
using System.Collections;
using System.IO;
using System.Linq;
using UnityEngine;

/// <summary>
/// Smoke test of ONE animated NPC inside the compiled player (separate from the benchmark: it never runs inside the measured player).
/// It plays Walk and Run and, over real frames, checks in the running executable that: the states exist, the clip is playing, its time advances, and the bones
/// really move (maximum bone rotation change and translation). Exit code 0 only when both clips pass; smoke.json holds the evidence.
/// </summary>
public sealed class CityBenchSmoke : MonoBehaviour
{
    [Serializable] public sealed class ClipResult
    {
        public string clip;
        public bool stateFound, isPlaying, timeAdvances, bonesMove;
        public float startTime, endTime, maxBoneAngleDegrees, maxBoneTravel;
    }

    [Serializable] public sealed class Result
    {
        public string profile, unity, gpu;
        public int meshVertices, meshTriangles, bones;
        public bool skinnedRendererVisibleAtEnd;
        public ClipResult[] clips;
        public bool passed;
    }

    public Animation npc;
    public string profile;

    private IEnumerator Start()
    {
        var path = Environment.GetEnvironmentVariable("ASSETFORGE_BENCH_OUTPUT") ?? Application.persistentDataPath;
        Directory.CreateDirectory(path);
        var smr = npc.GetComponentInChildren<SkinnedMeshRenderer>();
        var bones = smr.bones;
        var mesh = smr.sharedMesh;
        var result = new Result
        {
            profile = profile, unity = Application.unityVersion, gpu = SystemInfo.graphicsDeviceName, meshVertices = mesh.vertexCount,
            meshTriangles = Enumerable.Range(0, mesh.subMeshCount).Sum(s => (int)(mesh.GetIndexCount(s) / 3)), bones = bones.Length,
        };
        var clips = new[] {"Walk", "Run"};
        result.clips = new ClipResult[clips.Length];
        for (var c = 0; c < clips.Length; c++)
        {
            var r = result.clips[c] = new ClipResult {clip = clips[c]};
            var state = npc[clips[c]];
            r.stateFound = state != null;
            if (state == null) continue;
            state.wrapMode = WrapMode.Loop;
            npc.Stop();
            npc.Play(clips[c]);
            yield return null;
            yield return null;
            r.startTime = state.time;
            var rotations = bones.Select(b => b.localRotation).ToArray();
            var positions = bones.Select(b => b.localPosition).ToArray();
            for (var frame = 0; frame < 45; frame++)
            {
                yield return null;
                for (var i = 0; i < bones.Length; i++)
                {
                    r.maxBoneAngleDegrees = Mathf.Max(r.maxBoneAngleDegrees, Quaternion.Angle(rotations[i], bones[i].localRotation));
                    r.maxBoneTravel = Mathf.Max(r.maxBoneTravel, Vector3.Distance(positions[i], bones[i].localPosition));
                }
            }
            r.endTime = state.time;
            r.isPlaying = npc.IsPlaying(clips[c]);
            r.timeAdvances = Mathf.Abs(r.endTime - r.startTime) > 1e-3f;
            r.bonesMove = r.maxBoneAngleDegrees > 1f || r.maxBoneTravel > 1e-3f;
        }
        result.skinnedRendererVisibleAtEnd = smr.isVisible;
        result.passed = result.clips.All(r => r.stateFound && r.isPlaying && r.timeAdvances && r.bonesMove) && result.skinnedRendererVisibleAtEnd;
        File.WriteAllText(Path.Combine(path, "smoke.json"), JsonUtility.ToJson(result, true));
        Application.Quit(result.passed ? 0 : 1);
    }
}
