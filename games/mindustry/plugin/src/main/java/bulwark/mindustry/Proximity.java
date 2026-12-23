package bulwark.mindustry;

import arc.struct.ObjectSet;
import arc.struct.OrderedSet;
import arc.util.Log;
import java.lang.reflect.Field;
import mindustry.gen.Building;
import mindustry.world.Tile;
import sun.misc.Unsafe;

/**
 * Gives each building's list of neighbours a fixed order, so a seeded run with drills and belts
 * repeats.
 *
 * <p>In Mindustry v160.8, {@code Building.proximity} lists the buildings that touch a building, and
 * the game takes turns through it: a drill hands each item to the next neighbour that accepts it,
 * and a router does the same. {@code Building.updateProximity} fills the list. It walks the
 * building's edge tiles in a fixed order, puts each neighbour in a shared set, {@code tmpTiles}, to
 * drop the ones it meets twice, and then copies the set into the list. That set is an Arc
 * {@code ObjectSet}, which iterates by hash. {@code Building} has no {@code hashCode} of its own, so
 * the hash is the JVM's identity hash, which differs from one building to the next and from run to
 * run. {@code Building.removeFromProximity} goes through the same set. {@code Tile.tileSet}, a
 * second shared set of the same kind, sets the order in which {@code Tile.changeBuild} and
 * {@code Tile.setTeams} update the buildings around a changed tile.
 *
 * <p>This class replaces both sets with an {@link OrderedSet}, Arc's own subclass that iterates in
 * the order the entries were added. {@code updateProximity} then lists neighbours as the edge walk
 * meets them, and a neighbour built later adds itself at the end. So the list depends only on what
 * was built where, and in what order. The sets hold the same buildings as before.
 *
 * <p>Both fields are {@code static final}, which reflection refuses to write, so this uses
 * {@code sun.misc.Unsafe}. Java has marked those methods for removal: decision 0014 has the dates. It
 * must run before any map loads, because the JVM may compile a method
 * with the value of a {@code static final} field built in.
 */
final class Proximity {

    private static boolean installed;

    private Proximity() {
    }

    /**
     * Replace both sets. Call it once, from the plugin's {@code init}, before any map loads. If
     * this build lacks a field the class needs, it logs why, and {@link #ready()} stays false.
     */
    static void install() {
        try {
            Field unsafeField = Unsafe.class.getDeclaredField("theUnsafe");
            unsafeField.setAccessible(true);
            Unsafe unsafe = (Unsafe) unsafeField.get(null);
            Field neighbours = set(Building.class, "tmpTiles");
            Field changed = set(Tile.class, "tileSet");
            replace(unsafe, neighbours);
            replace(unsafe, changed);
            installed = true;
        } catch (ReflectiveOperationException | RuntimeException | LinkageError e) {
            // A LinkageError is what a Java version without these Unsafe methods would throw.
            Log.err("bulwark proximity: cannot give neighbours a fixed order", e);
        }
    }

    /** Whether neighbours have a fixed order, so a reset can start a repeatable run. */
    static boolean ready() {
        return installed;
    }

    /** The static field that holds one of the sets, once it is known to hold a plain ObjectSet. */
    private static Field set(Class<?> owner, String name) throws ReflectiveOperationException {
        Field field = owner.getDeclaredField(name);
        field.setAccessible(true);
        // Reading the value also makes sure the class has run its static initialiser, which would
        // otherwise overwrite the new set later.
        Object value = field.get(null);
        if (field.getType() != ObjectSet.class || value == null || value.getClass() != ObjectSet.class) {
            throw new IllegalStateException(owner.getName() + "." + name + " is not a plain ObjectSet");
        }
        return field;
    }

    @SuppressWarnings("deprecation")
    private static void replace(Unsafe unsafe, Field field) throws IllegalAccessException {
        Object ordered = new OrderedSet<Object>();
        unsafe.putObjectVolatile(unsafe.staticFieldBase(field), unsafe.staticFieldOffset(field), ordered);
        if (field.get(null) != ordered) {
            throw new IllegalStateException(field + " did not take the new set");
        }
    }
}
