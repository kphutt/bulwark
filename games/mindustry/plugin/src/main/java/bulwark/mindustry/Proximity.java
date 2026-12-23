package bulwark.mindustry;

import arc.struct.ObjectSet;
import arc.struct.Seq;
import arc.util.Log;
import java.lang.reflect.Field;
import mindustry.gen.Building;
import mindustry.world.Tile;

/**
 * Gives each building's list of neighbours a fixed order, so a seeded run with drills and belts
 * repeats.
 *
 * <p>In Mindustry v160.8, {@code Building.proximity} lists the buildings that touch a building, and
 * the game takes turns through it: a drill hands each item to the next neighbour that accepts it,
 * and a router does the same. {@code Building.updateProximity} fills the list. It puts each
 * neighbour in a shared set, {@code tmpTiles}, to drop the ones it meets twice, and then copies the
 * set into the list. That set is an Arc {@code ObjectSet}, which iterates by hash. {@code Building}
 * has no {@code hashCode} of its own, so the hash is the JVM's identity hash, which differs from run
 * to run. {@code Building.removeFromProximity} goes through the same set. {@code Tile.tileSet}, a
 * second shared set of the same kind, sets the order in which {@code Tile.changeBuild} and
 * {@code Tile.setTeams} update the buildings around a changed tile.
 *
 * <p>The game keeps both sets. An {@code ObjectSet} makes two iterators the first time it is
 * iterated, keeps them in the private fields {@code iterator1} and {@code iterator2}, and hands them
 * out from then on. This class puts two of its own there, which go through the same buildings by
 * position: west to east, and south to north where x is the same. A neighbour built later still adds
 * itself at the end of the list, as it does in the game. So the list depends only on what was built
 * where, and in what order.
 *
 * <p>All but {@code tmpTiles} are private, so this uses reflection. It reads the two fields that hold
 * the sets, which are {@code final}, and writes only the two iterator fields, which are not.
 */
final class Proximity {

    private static boolean installed;

    private Proximity() {
    }

    /**
     * Give both sets iterators in a fixed order. Call it once, from the plugin's {@code init},
     * before any map loads. If this build lacks a field the class needs, or a field holds something
     * else, it logs why, and {@link #ready()} stays false.
     */
    static void install() {
        try {
            order(set(Building.class, "tmpTiles"));
            order(set(Tile.class, "tileSet"));
            installed = true;
        } catch (ReflectiveOperationException | RuntimeException e) {
            Log.err("bulwark proximity: cannot give neighbours a fixed order", e);
        }
    }

    /** Whether neighbours have a fixed order, so a reset can start a repeatable run. */
    static boolean ready() {
        return installed;
    }

    /** The set a static field holds, once it is known to be a plain ObjectSet. */
    @SuppressWarnings("unchecked")
    private static ObjectSet<Building> set(Class<?> owner, String name) throws ReflectiveOperationException {
        Field field = owner.getDeclaredField(name);
        field.setAccessible(true);
        Object value = field.get(null);
        if (value == null || value.getClass() != ObjectSet.class) {
            throw new IllegalStateException(owner.getName() + "." + name + " is not a plain ObjectSet");
        }
        return (ObjectSet<Building>) value;
    }

    private static void order(ObjectSet<Building> set) throws ReflectiveOperationException {
        for (String name : new String[] {"iterator1", "iterator2"}) {
            Field field = ObjectSet.class.getDeclaredField(name);
            field.setAccessible(true);
            field.set(set, new ByPosition(set));
        }
        // The set hands its two iterators out in turn, so two calls see both.
        if (!(set.iterator() instanceof ByPosition) || !(set.iterator() instanceof ByPosition)) {
            throw new IllegalStateException("ObjectSet.iterator does not use the new iterators");
        }
    }

    /** Goes through a set of buildings by position. The set resets it before each use. */
    private static final class ByPosition extends ObjectSet.ObjectSetIterator<Building> {

        private final ObjectSet<Building> buildings;
        private final Seq<Building> order = new Seq<>();
        private int next;

        ByPosition(ObjectSet<Building> buildings) {
            super(buildings);
            this.buildings = buildings;
        }

        @Override
        public void reset() {
            super.reset();
            if (buildings == null) {
                // The parent's constructor calls reset before this class has its fields.
                return;
            }
            order.clear();
            new ObjectSet.ObjectSetIterator<>(buildings).toSeq(order);
            order.sort((a, b) -> Integer.compare(a.pos(), b.pos()));
            next = 0;
            hasNext = next < order.size;
        }

        /** The next building. {@code hasNext()} is the parent's, which reads the field set here. */
        @Override
        public Building next() {
            Building building = order.get(next++);
            hasNext = next < order.size;
            return building;
        }

        @Override
        public void remove() {
            throw new UnsupportedOperationException("the game does not remove while it goes through these sets");
        }
    }
}
