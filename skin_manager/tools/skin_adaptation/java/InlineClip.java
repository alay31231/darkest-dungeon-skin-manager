// Sample the installed Spine 2.1 runtime without opening a window.
// RGB frames on stdout are consumed by the local video encoder.
import com.badlogic.gdx.files.FileHandle;
import com.badlogic.gdx.graphics.*;
import com.badlogic.gdx.graphics.g2d.*;
import com.badlogic.gdx.graphics.glutils.PixmapTextureData;
import com.esotericsoftware.spine.*;
import com.esotericsoftware.spine.attachments.*;
import java.awt.image.BufferedImage;
import java.io.*;
import javax.imageio.ImageIO;

public final class InlineClip {
    static final int WIDTH = 480, HEIGHT = 320, FPS = 24;
    static final short[] QUAD = {0,1,2,2,3,0};
    static final class Page extends Texture {
        final int width, height;
        final int[] pixels;
        Page(BufferedImage image) {
            super(3553, 0, new PixmapTextureData(null, Pixmap.Format.RGBA8888, false, false));
            width = image.getWidth(); height = image.getHeight();
            pixels = image.getRGB(0,0,width,height,null,0,width);
        }
        public int getWidth() { return width; }
        public int getHeight() { return height; }
        public void load(TextureData data) { }
        public void setWrap(TextureWrap x, TextureWrap y) { }
        public void setFilter(TextureFilter min, TextureFilter mag) { }
    }

    final byte[] pixels = new byte[WIDTH * HEIGHT * 3];
    double left = Double.POSITIVE_INFINITY, bottom = Double.POSITIVE_INFINITY;
    double right = Double.NEGATIVE_INFINITY, top = Double.NEGATIVE_INFINITY;
    double scale, centerX, centerY;

    void triangle(Page page, float[] v, int a, int b, int c, boolean add) {
        double ax = WIDTH/2.0 + (v[a]-centerX)*scale, ay = HEIGHT/2.0 - (v[a+1]-centerY)*scale;
        double bx = WIDTH/2.0 + (v[b]-centerX)*scale, by = HEIGHT/2.0 - (v[b+1]-centerY)*scale;
        double cx = WIDTH/2.0 + (v[c]-centerX)*scale, cy = HEIGHT/2.0 - (v[c+1]-centerY)*scale;
        double det = (bx-ax)*(cy-ay)-(cx-ax)*(by-ay);
        if (Math.abs(det) < 0.00001) return;
        int tint = Float.floatToRawIntBits(v[a+2]);
        int x0 = Math.max(0,(int)Math.floor(Math.min(ax, Math.min(bx,cx))));
        int x1 = Math.min(WIDTH-1,(int)Math.ceil(Math.max(ax, Math.max(bx,cx))));
        int y0 = Math.max(0,(int)Math.floor(Math.min(ay, Math.min(by,cy))));
        int y1 = Math.min(HEIGHT-1,(int)Math.ceil(Math.max(ay, Math.max(by,cy))));
        for (int y=y0;y<=y1;y++) for (int x=x0;x<=x1;x++) {
            double dx=x+.5-ax, dy=y+.5-ay;
            double t=(dx*(cy-ay)-dy*(cx-ax))/det, u=((bx-ax)*dy-(by-ay)*dx)/det;
            if (t<0 || u<0 || t+u>1) continue;
            int tx=(int)((v[a+3]+t*(v[b+3]-v[a+3])+u*(v[c+3]-v[a+3]))*page.width);
            int ty=(int)((v[a+4]+t*(v[b+4]-v[a+4])+u*(v[c+4]-v[a+4]))*page.height);
            int argb=page.pixels[Math.max(0,Math.min(page.height-1,ty))*page.width+Math.max(0,Math.min(page.width-1,tx))];
            double alpha=(argb>>>24)/255.0*Math.min(1.0,(tint>>>24)/254.0);
            if (alpha<=0) continue;
            int target=(y*WIDTH+x)*3;
            for (int channel=0;channel<3;channel++) {
                int src=(argb >>> (16-channel*8)) & 255;
                int color=(tint >>> (channel*8)) & 255;
                int dst=pixels[target+channel]&255;
                pixels[target+channel]=(byte)Math.min(255,Math.round(src*color/255.0*alpha+dst*(add?1:1-alpha)));
            }
        }
    }

    void pose(Skeleton skeleton, boolean measure) {
        for (Slot slot : skeleton.getDrawOrder()) {
            Attachment item=slot.getAttachment();
            float[] vertices; short[] triangles; TextureRegion region;
            if (item instanceof RegionAttachment) {
                RegionAttachment r=(RegionAttachment)item; r.updateWorldVertices(slot,false);
                vertices=r.getWorldVertices(); triangles=QUAD; region=r.getRegion();
            } else if (item instanceof MeshAttachment) {
                MeshAttachment m=(MeshAttachment)item; m.updateWorldVertices(slot,false);
                vertices=m.getWorldVertices(); triangles=m.getTriangles(); region=m.getRegion();
            } else if (item instanceof SkinnedMeshAttachment) {
                SkinnedMeshAttachment m=(SkinnedMeshAttachment)item; m.updateWorldVertices(slot,false);
                vertices=m.getWorldVertices(); triangles=m.getTriangles(); region=m.getRegion();
            } else continue;
            if (measure) {
                for (int i=0;i<vertices.length;i+=5) {
                    left=Math.min(left,vertices[i]); right=Math.max(right,vertices[i]);
                    bottom=Math.min(bottom,vertices[i+1]); top=Math.max(top,vertices[i+1]);
                }
            } else {
                for(int i=0;i<triangles.length;i+=3)
                    triangle((Page)region.getTexture(),vertices,triangles[i]*5,triangles[i+1]*5,
                             triangles[i+2]*5,slot.getData().getAdditiveBlending());
            }
        }
    }
    static boolean hasVisiblePixels(BufferedImage image) {
        int[] row = new int[image.getWidth()];
        for (int y = 0; y < image.getHeight(); y++) {
            image.getRGB(0, y, row.length, 1, row, 0, row.length);
            for (int pixel : row) if ((pixel >>> 24) != 0) return true;
        }
        return false;
    }

    void render(String file, String animation) throws Exception {
        FileHandle skel=new FileHandle(file);
        TextureAtlas.TextureAtlasData atlas=new TextureAtlas.TextureAtlasData(
            skel.sibling(skel.nameWithoutExtension()+".atlas"),skel.parent(),false);
        boolean visible = false;
        for (TextureAtlas.TextureAtlasData.Page page : atlas.getPages()) {
            BufferedImage image = ImageIO.read(page.textureFile.file());
            visible |= hasVisiblePixels(image);
            page.texture = new Page(image);
        }
        if (!visible) throw new IOException("动作贴图完全透明");
        SkeletonData data=new SkeletonBinary(new TextureAtlas(atlas)).readSkeletonData(skel);
        Skeleton skeleton=new Skeleton(data);
        com.esotericsoftware.spine.Animation clip=data.findAnimation(animation);
        if (clip == null) throw new IOException("骨骼中找不到动作 " + animation);
        byte[] firstFrame = null;
        boolean moving = false;
        int frames=Math.max(2,Math.round(clip.getDuration()*FPS));
        if (frames>FPS*20) throw new IOException("动作超过 20 秒");
        BufferedOutputStream out=new BufferedOutputStream(System.out,1024*1024);
        for(int pass=0;pass<2;pass++) {
            if(pass==1) {
                if (!(right>left && top>bottom)) throw new IOException("动作没有可见骨骼");
                scale=Math.min((WIDTH-32)/(right-left),(HEIGHT-24)/(top-bottom));
                centerX=(left+right)/2; centerY=(bottom+top)/2;
            }
            for(int i=0;i<frames;i++) {
                skeleton.setToSetupPose();
                clip.apply(skeleton,-1,clip.getDuration()*i/frames,false,null);
                skeleton.updateWorldTransform();
                if(pass==1) {
                    for(int k=0;k<pixels.length;k+=3) {pixels[k]=22;pixels[k+1]=23;pixels[k+2]=31;}
                }
                pose(skeleton,pass==0);
                if(pass==1) {
                    if(firstFrame==null) firstFrame=pixels.clone();
                    else if(!moving) {
                        int changed=0;
                        for(int k=0;k<pixels.length;k+=3) {
                            int diff=Math.abs((pixels[k]&255)-(firstFrame[k]&255))
                                + Math.abs((pixels[k+1]&255)-(firstFrame[k+1]&255))
                                + Math.abs((pixels[k+2]&255)-(firstFrame[k+2]&255));
                            if(diff>18 && ++changed>=12) { moving=true; break; }
                        }
                    }
                    out.write(pixels);
                }
            }
        }
        if(!moving) throw new IOException("动作没有可见的画面变化");
        out.flush();
    }
    public static void main(String[] args) throws Exception {
        if ("--utf8-args".equals(args[0])) {
            String[] decoded = new String[args.length - 1];
            for (int i = 0; i < decoded.length; i++) {
                decoded[i] = new String(java.util.Base64.getDecoder().decode(args[i + 1]),
                                        java.nio.charset.StandardCharsets.UTF_8);
            }
            args = decoded;
        }
        if ("--check-alpha".equals(args[0])) {
            for (int i = 1; i < args.length; i++)
                if (hasVisiblePixels(ImageIO.read(new File(args[i])))) {
                    System.out.println("visible");
                    return;
                }
            System.out.println("transparent");
            return;
        }
        new InlineClip().render(args[0], args[1]);
    }
}
