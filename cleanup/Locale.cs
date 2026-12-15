// SPDX-License-Identifier: GPL-3.0-only
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Text;
using System.Web.Script.Serialization;

namespace OlkCleanup
{
    // Embed both catalogs so a standalone copy needs no sidecar files or database.
    internal static class Locale
    {
        private static Dictionary<string, string> messages = Load("en");

        private static Dictionary<string, string> Load(string language)
        {
            var assembly = Assembly.GetExecutingAssembly();
            using (var input = assembly.GetManifestResourceStream(language + ".json"))
            using (var reader = new StreamReader(input, Encoding.UTF8))
                return new JavaScriptSerializer().Deserialize<Dictionary<string, string>>(reader.ReadToEnd());
        }

        internal static void Select(string language) { messages = Load(language); }
        internal static string Get(string key) { return messages[key]; }
    }
}
