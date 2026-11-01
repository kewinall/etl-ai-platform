import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.util.Properties;
import java.util.UUID;

/** Read-only proof that an exact fenced Run has no final or ledger rows. */
class P4CustomerAbsentVerifier {
    private static void require(boolean valid) {
        if (!valid) throw new IllegalStateException("P4 fenced absence oracle mismatch");
    }

    private static long count(Connection connection, String sql, String value) throws Exception {
        try (PreparedStatement statement = connection.prepareStatement(sql)) {
            statement.setQueryTimeout(20);
            statement.setString(1, value);
            try (ResultSet rows = statement.executeQuery()) {
                require(rows.next());
                long count = rows.getLong(1);
                require(!rows.next());
                return count;
            }
        }
    }

    public static void main(String[] args) throws Exception {
        require(args.length == 3);
        String run = args[0], scope = args[1], task = args[2];
        require(UUID.fromString(run).toString().equals(run));
        require(scope.matches("[0-9a-f]{64}"));
        require(UUID.fromString(task).toString().equals(task));
        String password = new BufferedReader(new InputStreamReader(System.in)).readLine();
        require(password != null && !password.isEmpty() && password.length() <= 128);
        Class.forName("com.vertica.jdbc.Driver");
        Properties properties = new Properties();
        properties.setProperty("user", "etl_ai_trial_verifier");
        properties.setProperty("password", password);
        properties.setProperty("TLSmode", "disable");
        properties.setProperty("ConnectionLoadBalance", "0");
        properties.setProperty("Label", "WS0059_P4_CUSTOMER_ABSENT_VERIFY");
        try (Connection connection = DriverManager.getConnection(
                "jdbc:vertica://vertica-lab:5433/AIServer", properties)) {
            connection.setReadOnly(true);
            try (PreparedStatement fence = connection.prepareStatement(
                    "SELECT scope_key,task_id FROM etl_ai_p4_runtime.fenced_runs " +
                    "WHERE run_id=?")) {
                fence.setQueryTimeout(20);
                fence.setString(1, run);
                try (ResultSet rows = fence.executeQuery()) {
                    require(rows.next() && scope.equals(rows.getString(1))
                            && task.equals(rows.getString(2)) && !rows.next());
                }
            }
            require(count(connection,
                    "SELECT COUNT(*) FROM etl_ai_p4_runtime.batch_ledger " +
                    "WHERE batch_key=?", run) == 0);
            require(count(connection,
                    "SELECT COUNT(*) FROM etl_ai_p4_runtime.batch_ledger " +
                    "WHERE scope_key=?", scope) == 0);
            require(count(connection,
                    "SELECT COUNT(*) FROM etl_ai_p4_customer.region_counts " +
                    "WHERE _etl_batch_key=?", run) == 0);
            System.out.println("{\"status\":\"VERIFIED_ABSENT\",\"final_rows\":0," +
                    "\"ledger_rows\":0,\"fenced\":true,\"read_only\":true}");
        }
    }
}
