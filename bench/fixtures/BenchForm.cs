// Benchmark fixture T3: a WinForms order form, as its own .exe (Codex computer use does not list windows
// hosted by powershell.exe). Each Submit appends the field values to the JSON list in args[0], clears the form
// and shows "Submitted N". Build: build_form.ps1.
using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Text;
using System.Windows.Forms;
using System.Reflection;

[assembly: AssemblyTitle("Bench Order Form")]
[assembly: AssemblyProduct("Bench Order Form")]

class BenchForm : Form
{
    readonly string outPath;
    readonly TextBox name = new TextBox(), email = new TextBox(), notes = new TextBox();
    readonly ComboBox country = new ComboBox();
    readonly NumericUpDown qty = new NumericUpDown();
    readonly RadioButton standard = new RadioButton(), express = new RadioButton();
    readonly CheckBox agree = new CheckBox();
    readonly Label status = new Label();
    readonly List<string> records = new List<string>();
    int y = 16;

    BenchForm(string outPath)
    {
        this.outPath = outPath;
        Text = "Bench Order Form";
        StartPosition = FormStartPosition.Manual;
        Location = new Point(-2000, -2000);  // the runner moves it to the centre
        ClientSize = new Size(520, 420);
        Font = new Font("Segoe UI", 10);

        AddRow("Full name", name);
        AddRow("Email", email);
        country.DropDownStyle = ComboBoxStyle.DropDownList;
        country.Items.AddRange(new object[] { "Austria", "Brazil", "Canada", "Denmark", "Japan", "Kenya", "Norway", "Portugal" });
        AddRow("Country", country);
        qty.Minimum = 0; qty.Maximum = 99;
        AddRow("Quantity", qty);
        var ship = new Panel { Height = 28 };
        standard.Text = "Standard"; standard.AccessibleName = "Standard"; standard.Checked = true; standard.Location = new Point(0, 0);
        express.Text = "Express"; express.AccessibleName = "Express"; express.Location = new Point(140, 0);
        ship.Controls.Add(standard); ship.Controls.Add(express);
        AddRow("Shipping", ship);
        AddRow("Notes", notes);
        agree.Text = "I agree to the terms";
        AddRow("Terms", agree);

        var submit = new Button { Text = "Submit", Location = new Point(150, y), Width = 120, Height = 32 };
        submit.Click += (s, e) => Submit();
        Controls.Add(submit);
        status.Location = new Point(290, y + 6); status.AutoSize = true; status.Text = "Not submitted";
        status.AccessibleName = "Status";
        Controls.Add(status);
    }

    void AddRow(string label, Control control)
    {
        Controls.Add(new Label { Text = label, Location = new Point(16, y + 3), AutoSize = true });
        control.Location = new Point(150, y); control.Width = 340; control.AccessibleName = label;
        Controls.Add(control);
        y += 40;
    }

    static string J(string s)
    {
        var b = new StringBuilder("\"");
        foreach (var c in s ?? "")
        {
            if (c == '"' || c == '\\') b.Append('\\').Append(c);
            else if (c < ' ') b.AppendFormat("\\u{0:x4}", (int)c);
            else b.Append(c);
        }
        return b.Append('"').ToString();
    }

    void Submit()
    {
        records.Add("{" + string.Join(", ", new[] {
            "\"name\": " + J(name.Text), "\"email\": " + J(email.Text),
            "\"country\": " + J(country.SelectedItem as string ?? ""), "\"quantity\": " + (int)qty.Value,
            "\"shipping\": " + J(express.Checked ? "Express" : "Standard"), "\"notes\": " + J(notes.Text),
            "\"agree\": " + (agree.Checked ? "true" : "false"), "\"submitted_at\": " + J(DateTime.Now.ToString("o")) }) + "}");
        File.WriteAllText(outPath, "[\n" + string.Join(",\n", records) + "\n]\n", new UTF8Encoding(false));
        name.Text = ""; email.Text = ""; country.SelectedIndex = -1; qty.Value = 0;
        standard.Checked = true; notes.Text = ""; agree.Checked = false;
        status.Text = "Submitted " + records.Count;
    }

    [STAThread]
    static void Main(string[] args)
    {
        Application.EnableVisualStyles();
        Application.Run(new BenchForm(args.Length > 0 ? args[0] : @"C:\bench\out\t3.json"));
    }
}
