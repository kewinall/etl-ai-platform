import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.Properties;
import java.util.UUID;

/** Isolated customer Run fence; serializes against the fixed final writer guard. */
class P4CustomerRunFence {
    private static void require(boolean valid) {
        if (!valid) throw new IllegalStateException("P4 fence scope invalid");
    }

    public static void main(String[] args) throws Exception {
        boolean marker = args.length == 4
                && "WAIT_FENCE_MARKER".equals(args[3])
                && "isolated".equals(System.getenv("ETL_AI_P4_TEST_ONLY"));
        require(args.length == 3 || marker);
        String run = args[0], scope = args[1], task = args[2];
        require(UUID.fromString(run).toString().equals(run));
        require(scope.matches("[0-9a-f]{64}"));
        require(UUID.fromString(task).toString().equals(task));
        String password = new BufferedReader(new InputStreamReader(System.in)).readLine();
        require(password != null && !password.isEmpty() && password.length() <= 128);
        Class.forName("com.vertica.jdbc.Driver");
        Properties properties = new Properties();
        properties.setProperty("user", "etl_ai_trial_fencer");
        properties.setProperty("password", password);
        properties.setProperty("TLSmode", "disable");
        properties.setProperty("ConnectionLoadBalance", "0");
        properties.setProperty("Label", "WS0059_P4_CUSTOMER_FENCE");
        try (Connection connection = DriverManager.getConnection(
                "jdbc:vertica://vertica-lab:5433/AIServer", properties)) {
            connection.setAutoCommit(false);
            try {
                if (marker) {
                    System.out.println("P4_FENCE_WAIT_STARTED");
                    System.out.flush();
                }
                try (PreparedStatement guard = connection.prepareStatement(
                        "UPDATE etl_ai_p4_runtime.write_guard " +
                        "SET generation=generation+1 WHERE scope='etl_ai_p4_customer.region_counts'")) {
                    guard.setQueryTimeout(20);
                    require(guard.executeUpdate() == 1);
                }
                try (PreparedStatement existing = connection.prepareStatement(
                        "SELECT scope_key,task_id FROM etl_ai_p4_runtime.fenced_runs " +
                        "WHERE run_id=?")) {
                    existing.setQueryTimeout(20);
                    existing.setString(1, run);
                    try (ResultSet rows = existing.executeQuery()) {
                        if (rows.next()) {
                            require(scope.equals(rows.getString(1))
                                    && task.equals(rows.getString(2)) && !rows.next());
                            connection.rollback();
                            System.out.println("{\"status\":\"ALREADY_FENCED\"}");
                            return;
                        }
                    }
                }
                try (PreparedStatement fence = connection.prepareStatement(
                        "INSERT INTO etl_ai_p4_runtime.fenced_runs " +
                        "(run_id,scope_key,task_id) VALUES (?,?,?)")) {
                    fence.setQueryTimeout(20);
                    fence.setString(1, run);
                    fence.setString(2, scope);
                    fence.setString(3, task);
                    require(fence.executeUpdate() == 1);
                }
                connection.commit();
                System.out.println("{\"status\":\"FENCE_COMMITTED\"}");
            } catch (SQLException | RuntimeException failure) {
                try { connection.rollback(); } catch (SQLException ignored) { }
                String state = failure instanceof SQLException
                        ? ((SQLException) failure).getSQLState() : "NONE";
                System.err.println("P4_CAUSE=" + failure.getClass().getSimpleName()
                        + " SQLSTATE=" + state + " PHASE=fence");
                throw new IllegalStateException("P4 fence outcome UNKNOWN");
            }
        }
    }
}
