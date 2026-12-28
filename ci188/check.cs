using DocumentFormat.OpenXml; using DocumentFormat.OpenXml.Packaging; using DocumentFormat.OpenXml.Validation;
foreach (var path in Directory.GetFiles("/tmp/made").OrderBy(x => x)) {
  var found = new Dictionary<string,int>();
  try {
    using OpenXmlPackage doc = path.EndsWith(".docx") ? WordprocessingDocument.Open(path, false) : PresentationDocument.Open(path, false);
    foreach (var e in new OpenXmlValidator(FileFormatVersions.Office2019).Validate(doc)) { var k = $"{e.Part?.Uri} {e.Description}"; found[k] = found.GetValueOrDefault(k) + 1; }
  } catch (Exception e) { found[e.GetType().Name + " " + e.Message] = 1; }
  Console.WriteLine($"RES 검사 {Path.GetFileName(path)}: 오류 {found.Values.Sum()}");
  foreach (var one in found.Take(6)) Console.WriteLine($"RES    {one.Value}번 {one.Key}");
}
