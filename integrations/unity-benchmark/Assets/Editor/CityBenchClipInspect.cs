using System;
using System.IO;
using System.Linq;
using System.Text;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

/// <summary>
/// Read-only diagnostic: what did Unity actually import for the NPC, and what does the generated scene's Animation component really hold?
/// Reports (a) the AnimationClips inside Assets/BenchmarkGenerated/npc-motion/motion.fbx (name, length, legacy flag, frame rate, curve count),
/// (b) the model importer's animation type and clip definitions, (c) for the first NPC of the scene: the Animation component, its clip count and
/// the states named Walk / Run (null = the NullReferenceException cause in CityBenchScene.Configure).
///   Unity.exe -batchmode -nographics -projectPath &lt;project&gt; -executeMethod CityBenchClipInspect.Run   env ASSETFORGE_AUDIT_OUT=&lt;file.txt&gt;
/// </summary>
public static class CityBenchClipInspect
{
    public static void Run()
    {
        var text = new StringBuilder();
        var code = 0;
        try
        {
            const string fbx = "Assets/BenchmarkGenerated/npc-motion/motion.fbx";
            text.AppendLine("unity " + Application.unityVersion);
            var importer = (ModelImporter)AssetImporter.GetAtPath(fbx);
            text.AppendLine($"importer: animationType={importer.animationType} importAnimation={importer.importAnimation} clipAnimations={importer.clipAnimations.Length} defaultClipAnimations={importer.defaultClipAnimations.Length}");
            foreach (var c in importer.clipAnimations) text.AppendLine($"  clipAnimations: '{c.name}' first={c.firstFrame} last={c.lastFrame} loop={c.loopTime}");
            foreach (var c in importer.defaultClipAnimations) text.AppendLine($"  defaultClip: '{c.name}' first={c.firstFrame} last={c.lastFrame}");
            var clips = AssetDatabase.LoadAllAssetsAtPath(fbx).OfType<AnimationClip>().ToArray();
            text.AppendLine($"clips in asset: {clips.Length}");
            foreach (var clip in clips)
                text.AppendLine($"  '{clip.name}' length={clip.length:F3}s legacy={clip.legacy} fps={clip.frameRate} empty={clip.empty} curves={AnimationUtility.GetCurveBindings(clip).Length} contains Walk={clip.name.IndexOf("Walk", StringComparison.OrdinalIgnoreCase) >= 0} contains Run={clip.name.IndexOf("Run", StringComparison.OrdinalIgnoreCase) >= 0}");
            var prefab = AssetDatabase.LoadAssetAtPath<GameObject>("Assets/BenchmarkGenerated/npc-motion/Motion.prefab");
            var prefabAnimation = prefab != null ? prefab.GetComponent<Animation>() : null;
            text.AppendLine($"Motion.prefab: found={prefab != null} Animation on root={prefabAnimation != null}");
            if (prefabAnimation != null)
            {
                text.AppendLine($"  clip count={prefabAnimation.GetClipCount()}");
                foreach (AnimationState state in prefabAnimation) text.AppendLine($"  state '{state.name}' clip={(state.clip != null ? state.clip.name : "null")} length={(state.clip != null ? state.clip.length : 0):F3}");
                text.AppendLine($"  Walk state null? {prefabAnimation["Walk"] == null}; Run state null? {prefabAnimation["Run"] == null}");
            }
            var scene = Environment.GetEnvironmentVariable("ASSETFORGE_AUDIT_SCENES") ?? "city-0100";
            EditorSceneManager.OpenScene($"Assets/BenchmarkGenerated/{scene}.unity", OpenSceneMode.Single);
            var bench = UnityEngine.Object.FindAnyObjectByType<CityBenchScene>();
            text.AppendLine($"scene {scene}: npcs={bench.npcs.Length} null Animation refs={bench.npcs.Count(a => a == null)}");
            for (var i = 0; i < Math.Min(6, bench.npcs.Length); i++)
            {
                var a = bench.npcs[i];
                if (a == null) { text.AppendLine($"  npc[{i}] Animation NULL"); code = 1; continue; }
                text.AppendLine($"  npc[{i}] '{a.name}' clipCount={a.GetClipCount()} Walk={(a["Walk"] != null)} Run={(a["Run"] != null)}");
                foreach (AnimationState state in a) text.AppendLine($"     state '{state.name}' clip={(state.clip != null ? state.clip.name : "null")}");
                if (a["Walk"] == null || a["Run"] == null) code = 1;
            }
        }
        catch (Exception error) { text.AppendLine("ERROR " + error); code = 1; }
        var path = Environment.GetEnvironmentVariable("ASSETFORGE_AUDIT_OUT") ?? "clip-inspect.txt";
        Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(path)));
        File.WriteAllText(path, text.ToString());
        if (Application.isBatchMode) EditorApplication.Exit(code);
    }
}
