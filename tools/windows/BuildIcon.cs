// Generate Windows icon sizes using the same project geometry as web/mark.svg.
using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.IO;

class BuildIcon
{
    static byte[] Frame(int size, bool demo)
    {
        using (var image = new Bitmap(size, size, PixelFormat.Format32bppArgb))
        using (var g = Graphics.FromImage(image))
        using (var stream = new MemoryStream())
        using (var bg = new SolidBrush(Color.FromArgb(12, 25, 37)))
        using (var fill = new LinearGradientBrush(new Point(5, 5), new Point(43, 43),
            demo ? Color.FromArgb(232, 216, 255) : Color.FromArgb(158, 255, 235),
            demo ? Color.FromArgb(157, 107, 239) : Color.FromArgb(36, 207, 177)))
        using (var pen = new Pen(fill, 2.6f))
        {
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.ScaleTransform(size / 48f, size / 48f);
            Point[] hex = {new Point(24,2), new Point(43,13), new Point(43,35),
                new Point(24,46), new Point(5,35), new Point(5,13)};
            g.FillPolygon(bg, hex);
            g.DrawPolygon(pen, hex);
            g.FillPolygon(fill, new [] {new Point(24,7), new Point(38,32), new Point(24,26), new Point(10,32)});
            g.FillPolygon(bg, new [] {new Point(24,16), new Point(20,24), new Point(24,22), new Point(28,24)});
            g.FillPolygon(fill, new [] {new Point(24,30), new Point(29,33), new Point(24,40), new Point(19,33)});
            image.Save(stream, ImageFormat.Png);
            return stream.ToArray();
        }
    }

    static void Main(string[] args)
    {
        int[] sizes = {16, 24, 32, 48, 64, 128, 256};
        byte[][] frames = Array.ConvertAll(sizes, size => Frame(size, args.Length > 1));
        using (var writer = new BinaryWriter(File.Create(args[0])))
        {
            writer.Write((short)0);
            writer.Write((short)1);
            writer.Write((short)frames.Length);
            int offset = 6 + frames.Length * 16;
            for (int i = 0; i < frames.Length; i++)
            {
                writer.Write((byte)sizes[i]);
                writer.Write((byte)sizes[i]);
                writer.Write((short)0);
                writer.Write((short)1);
                writer.Write((short)32);
                writer.Write(frames[i].Length);
                writer.Write(offset);
                offset += frames[i].Length;
            }
            foreach (byte[] frame in frames) writer.Write(frame);
        }
    }
}
