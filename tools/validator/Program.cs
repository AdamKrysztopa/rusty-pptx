using System.Text.Json;
using DocumentFormat.OpenXml;
using DocumentFormat.OpenXml.Packaging;
using DocumentFormat.OpenXml.Validation;

// Usage: validator <list-file>. The list holds one .pptx path per line; the output is one
// JSON object per input line: {"path": ..., "opened": bool, "errors": [{...}]}.
if (args.Length != 1)
{
    Console.Error.WriteLine("usage: validator <list-file>");
    return 2;
}

var validator = new OpenXmlValidator(FileFormatVersions.Microsoft365);
foreach (var line in File.ReadLines(args[0]))
{
    var path = line.Trim();
    if (path.Length == 0) continue;
    var errors = new List<object>();
    var opened = true;
    try
    {
        using var doc = PresentationDocument.Open(path, false);
        foreach (var e in validator.Validate(doc))
        {
            errors.Add(new
            {
                id = e.Id,
                type = e.ErrorType.ToString(),
                description = e.Description,
                part = e.Part?.Uri.ToString(),
                node = e.Path?.XPath,
            });
        }
    }
    catch (Exception ex) when (ex is OpenXmlPackageException or IOException or InvalidDataException or FileFormatException)
    {
        opened = false;
        errors.Add(new { id = "open", type = "Package", description = ex.Message, part = (string?)null, node = (string?)null });
    }
    Console.WriteLine(JsonSerializer.Serialize(new { path, opened, errors }));
}
return 0;
